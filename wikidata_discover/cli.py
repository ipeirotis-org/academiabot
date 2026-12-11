import argparse
import logging
import sys
from wikidata_discover.discovery import Discovery
from wikidata_discover.harvester import fetch_us_universities
from wikidata_discover import llm_helpers, run_log
import wikidata_discover.config as config


def positive_int(value: str) -> int:
    """argparse type: a whole number of 1 or more, else a clear error before any work."""
    try:
        n = int(value)
    except ValueError:
        n = 0
    if n < 1 or str(n) != value.strip().lstrip("+"):
        raise argparse.ArgumentTypeError(f"must be a whole number of 1 or more, got {value!r}")
    return n


def run_config(key_sources: dict, depth: int = 1) -> dict:
    """The configuration recorded in the runs row: providers, models, depth, and where
    each key came from (never the key itself)."""
    extra = {"subunit_sample": llm_helpers.SUBUNIT_SAMPLE} if llm_helpers.SUBUNIT_SAMPLE is not None else {}
    return {**extra, "providers": llm_helpers.available_providers(),
            "models": {"openai": config.LLM_MODEL, "anthropic": config.ANTHROPIC_MODEL,
                       "gemini": config.GEMINI_MODEL},
            "depth": depth, "only_provider": config.ONLY_PROVIDER, "key_sources": key_sources,
            "user_agent": config.USER_AGENT,
            "dataset": config.RUNLOG_DATASET, "bucket": config.RUNLOG_BUCKET}


def extract_setup_from(args):
    """The ExtractSetup for discover --depth 2. Without --extract: Shuo's week 6 choice
    (Anthropic, search on, no judge, 3 samples, union). Stops on a bad combination."""
    from wikidata_discover.extract_setup import ExtractSetup
    setup = ExtractSetup(mode=args.extract or "one", provider=args.extract_provider, samples=args.samples,
                         merge=args.merge, generators=tuple(args.generators), judge=args.judge)
    try:
        setup.check()
    except ValueError as e:
        raise SystemExit(f"discover: {e}. Nothing was run.")
    return setup


def check_only_provider() -> None:
    """Stop before any work when --provider names a provider that has no key."""
    if config.ONLY_PROVIDER and not llm_helpers.available_providers().get(config.ONLY_PROVIDER):
        raise SystemExit(f"--provider {config.ONLY_PROVIDER}: no API key for it in the environment, "
                         ".env, or Secret Manager. Nothing was run.")


def discover_with_run_log(qids, argv) -> None:
    """Run discovery for each QID and record the run in the run log."""
    from wikidata_discover.batch import operator_identity, source_identity, RESULTS_DIR
    key_sources = config.load_api_keys()
    check_only_provider()
    run_id = run_log.new_run_id("discover")
    run_dir = RESULTS_DIR / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    identity = source_identity(run_dir)
    log = run_log.start(run_id, command="discover", args={"argv": argv}, qids=qids,
                        who=operator_identity(), git_commit=identity, run_config=run_config(key_sources))
    log.attach_source_patch(run_dir, identity)
    outcome, done = "failed", []
    try:
        for qid in qids:
            try:
                Discovery(qid).discover_missing()
                done.append(qid)
            finally:
                log.flush()
        outcome = "ok"
    finally:
        status = log.finish(outcome, {"qids_done": done})
        config.console.print(f"[dim]{run_log.describe(status)}[/dim]")


def hierarchy_with_run_log(qids, argv, depth: int = 2, expand=None, search: bool = True,
                           decide: str = "choose", replay_searches=None, extract_setup=None,
                           replay_run=None, strict: bool = False, apply_rules: bool = False,
                           live_register: bool = False) -> None:
    """discover --depth 2: one hierarchy file per university (week 5), with the run log.
    Every input from the network is recorded in the run folder (week 8). With replay_run,
    the inputs come from that run's folder (see replay.py); strict stops on any miss."""
    from google.cloud import storage
    from wikidata_discover import hierarchy_file, node_register, subunits
    from wikidata_discover.batch import operator_identity, source_identity, RESULTS_DIR
    key_sources = config.load_api_keys()
    check_only_provider()
    run_id = run_log.new_run_id("discover")
    run_dir = RESULTS_DIR / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    identity = source_identity(run_dir)
    cfg = {**run_config(key_sources, depth), "expand": list(expand or []), "search": search, "decide": decide,
           "replay_searches": list(replay_searches or []),
           "extract": extract_setup.record() if extract_setup else None,
           "replay": replay_run, "strict": strict, "apply_rules": apply_rules, "live_register": live_register,
           "study_away_file": str(hierarchy_file.STUDY_AWAY_FILE.name)}
    log = run_log.start(run_id, command="discover", args={"argv": argv}, qids=qids,
                        who=operator_identity(), git_commit=identity, run_config=cfg)
    log.attach_source_patch(run_dir, identity)
    from wikidata_discover import llm_helpers, replay
    bucket = storage.Client(project=config.GCP_PROJECT).bucket(config.RUNLOG_BUCKET)
    store = node_register.RegisterStore(bucket, RESULTS_DIR / "hierarchy")
    recorder, replayer, out_dir = replay.Recorder(log), None, None
    if replay_run:
        replayer = replay.Replayer(replay.RunFolder(replay_run, bucket), strict=strict)
        saved = replayer.load("setup", "run")
        if saved:      # the old run's settings, so every cache key and search is the same
            from wikidata_discover.extract_setup import ExtractSetup
            if saved.get("extract"):
                extract_setup = ExtractSetup(**{**saved["extract"], "generators": tuple(saved["extract"]["generators"])})
            expand, decide, depth = saved.get("expand") or None, saved.get("decide", decide), saved.get("depth", depth)
            apply_rules = saved.get("apply_rules", apply_rules)
            config.console.print(f"Replay uses the settings of {replay_run}: {saved}")
        elif strict:
            raise config.ReplayMiss(f"replay {replay_run}: no saved settings (replay/setup/run.json)")
        if not live_register:
            store = replayer.register_copy(qids[0] if qids else "")  # read only, never written
            out_dir = run_dir / "hierarchy"                          # results/hierarchy is not touched
        llm_helpers._CACHE_DIR = run_dir / "replay_cache"            # results/cache is not touched
        n = replayer.restore_cache(llm_helpers._CACHE_DIR)
        replay_searches = list(replay_searches or [])
        config.console.print(f"Replaying run {replay_run}: {n} cache files" + (" (strict)" if strict else ""))
    aligner = None
    if search:            # week 6: every search, then an LLM decision
        from wikidata_discover import alignment, snapshot
        # --replay-searches: the search answers an earlier run saved are used instead of new
        # requests, so a second run tests the merge and id logic, not changes on Wikidata.
        preloaded = {}
        for old in replay_searches or []:
            preloaded.update(alignment.load_saved_responses(log._get_bucket(), old))
        if replayer is not None:
            preloaded.update(replayer.searches())
        if replay_searches:
            config.console.print(f"Replaying {len(preloaded)} saved search answers from {replay_searches}")
        aligner = hierarchy_file.SearchAligner(alignment.Searcher(log=log, preloaded=preloaded), decide,
                                               take_subtree=lambda q: snapshot.take_snapshot(q, max_units=300))
    from wikidata_discover import extract_setup as xs
    deps = hierarchy_file.Deps(pages=subunits.CitedPages(log), aligner=aligner,
                               extract=xs.make_extract(extract_setup) if extract_setup else None)   # one fetch per cited URL per run
    recorder.save("setup", "run", {"extract": extract_setup.record() if extract_setup else None,
                                   "expand": list(expand or []), "decide": decide, "depth": depth,
                                   "apply_rules": apply_rules})
    hierarchy_file.APPLY_RULES = apply_rules
    replay.wire(deps, recorder, replayer)
    replay.strict_guards(bool(replay_run and strict))
    llm_helpers.cache_write_hooks.append(recorder.upload_one)
    outcome, done = "failed", []
    try:
        for qid in qids:
            try:
                llm_helpers.cache_paths_touched.clear()
                if replayer is not None and not live_register:
                    store = replayer.register_copy(qid)
                s = hierarchy_file.run_university(qid, depth, log, store, deps, expand=expand, out_dir=out_dir)
                s["recorded_inputs"], s["cache_files_uploaded"] = recorder.saved, recorder.upload_cache()
                if replayer is not None:
                    s["replay"] = {"run": replay_run, "hits": replayer.hits, "misses": len(replayer.misses),
                                   "misses_list": replayer.misses[:50], "live_register": live_register,
                                   "register_writes_refused": getattr(store, "writes_refused", 0)}
                done.append({k: v for k, v in s.items() if k != "lookups"})
                config.console.print(
                    f"{qid} {s['label']}: {s['nodes']} nodes {s['by_level']}, alignment {s['by_alignment']}, "
                    f"{s['with_saved_page']} with a saved page, {s['with_flags']} with flags, "
                    f"{s['left_out']} left out. Wrote {s['file']}")
            finally:
                log.flush()
        outcome = "ok"
    finally:
        replay.strict_guards(False)
        if recorder.upload_one in llm_helpers.cache_write_hooks:
            llm_helpers.cache_write_hooks.remove(recorder.upload_one)
        status = log.finish(outcome, {"done": done})
        config.console.print(f"[dim]{run_log.describe(status)}[/dim]")


def subunits_with_run_log(qids, argv, fetch_pages: bool = True, no_item=None) -> None:
    """Ask for the sub-units of each QID and record the run in the run log."""
    from wikidata_discover import subunits
    from wikidata_discover.batch import operator_identity, source_identity, RESULTS_DIR
    key_sources = config.load_api_keys()
    check_only_provider()
    run_id = run_log.new_run_id("subunits")
    run_dir = RESULTS_DIR / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    identity = source_identity(run_dir)
    log = run_log.start(run_id, command="subunits", args={"argv": argv}, qids=qids,
                        who=operator_identity(), git_commit=identity, run_config=run_config(key_sources))
    log.attach_source_patch(run_dir, identity)
    outcome, done = "failed", []
    pages = subunits.CitedPages(log)     # one fetch per cited URL for the whole run
    try:
        jobs = [(q, None) for q in qids]
        if no_item:     # (label, website, parent QID) of a unit with no Wikidata item; inside the
            # try, so a failed parent lookup still writes the runs row
            jobs.append((None, subunits.no_item_unit(*no_item)))
        for qid, unit in jobs:
            try:
                s = subunits.subunits_for(qid, log, fetch_pages=fetch_pages, pages=pages, unit=unit)
                qid = qid or subunits.unit_stem(unit)
                done.append(s)
                config.console.print(f"{qid} {s['label']}: {s['outcome']}, {s['units']} sub-units from {s['provider']} "
                                     f"{s['by_type']}, {s['no_url']} without a URL, cited pages {s['pages']}. "
                                     f"Wrote {s['csv']}")
            finally:
                log.flush()
        outcome = "ok"
    finally:
        status = log.finish(outcome, {"done": done})
        config.console.print(f"[dim]{run_log.describe(status)}[/dim]")


def snapshot_command(args, argv) -> None:
    from wikidata_discover import snapshot
    from wikidata_discover.batch import is_qid
    qids = list(args.university_qids)
    bad = [q for q in qids if not is_qid(q)]
    if bad or (not qids and not args.all) or (qids and args.all):
        raise SystemExit("snapshot: give Q-IDs such as Q49210, or --all (not both). Bad: " + ", ".join(bad))
    if args.all:
        from google.cloud import storage
        qids = snapshot.load_university_list(storage.Client(project=config.GCP_PROJECT).bucket(config.RUNLOG_BUCKET))
    snapshot.run_snapshots(qids, args.run_id, argv, report=config.console.print)


def run_cli():
    parser = argparse.ArgumentParser(
        description="Wikidata tools: discover divisions or harvest universities"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # Can call discover for many QIDs at the same time
    d = sub.add_parser("discover", help="Find missing divisions for a university")
    d.add_argument(
    "university_qids",
    nargs="+",
    help="One or more Wikidata Q-IDs (e.g. Q49210 Q49115 ...)",
    )
    d.add_argument("--llm", dest="llm_model", default=None)
    d.add_argument("--provider", choices=config.PROVIDERS, default=None,
                   help="Run one AI alone, for extraction and matching. Default: the first that answers")
    d.add_argument("--depth", type=int, choices=(1, 2), default=1,
                   help="1: schools only (default). 2: the hierarchy file, with departments (week 5)")
    d.add_argument("--expand", nargs="+", default=None, metavar="QID_OR_NAME",
                   help="With --depth 2: look up level 2 only below these units (a pilot)")
    d.add_argument("--decide", choices=("choose", "yes-no"), default="choose",
                   help="With --depth 2: how an LLM picks the Wikidata item. choose: one item from the list "
                        "or none (default). yes-no: one yes-or-no question per item (research question A1)")
    d.add_argument("--replay-searches", nargs="+", default=None, metavar="RUN_ID",
                   help="With --depth 2: use the search answers these runs saved instead of asking Wikidata "
                        "again (a search they did not save is still sent)")
    d.add_argument("--no-search", action="store_true",
                   help="With --depth 2: align against the snapshot only, as in week 5")
    d.add_argument("--extract", choices=("one", "judge"), default=None,
                   help="Extraction setup (depth 2). one: one provider, --samples times, merged by --merge "
                        "(default: Anthropic, 3 samples, union). judge: two --generators and a --judge")
    d.add_argument("--extract-provider", choices=config.PROVIDERS, default="anthropic",
                   help="--extract one: the provider (default anthropic)")
    d.add_argument("--samples", type=positive_int, default=3, help="--extract one: samples per unit (default 3)")
    d.add_argument("--merge", choices=("union", "2of3"), default="union",
                   help="--extract one: union keeps every name; 2of3 keeps a name 2 or more samples give")
    d.add_argument("--generators", nargs=2, choices=config.PROVIDERS, default=("openai", "anthropic"),
                   help="--extract judge: the two generators")
    d.add_argument("--judge", choices=config.PROVIDERS, default="gemini", help="--extract judge: the judge")
    d.add_argument("--replay", default=None, metavar="RUN_ID",
                   help="Depth 2: read every input (snapshot, units, pages, searches, LLM answers, the id "
                        "register) from that run's folder; the register is never written")
    d.add_argument("--live-register", action="store_true",
                   help="With --replay: use and write today's id register and results/hierarchy, so a rerun "
                        "with new rules keeps every unit's id and gives the final file")
    d.add_argument("--strict", action="store_true",
                   help="With --replay: stop on any input that is not in the run folder; nothing is sent")
    d.add_argument("--apply-rules", action="store_true",
                   help="Depth 2: apply docs/MODELING_RULES.md (modeling_rules.py): leave out offices and the "
                        "university itself, flag open rules as 'held: rule open', rank and qualifiers per link")
    d.add_argument("--debug", action="store_true", help="Enable debug logging")

    u = sub.add_parser("subunits", help="Ask an AI for the sub-units of a university or school")
    u.add_argument("unit_qids", nargs="*", help="Q-IDs of units (e.g. Q770467 for NYU Stern)")
    u.add_argument("--no-item", nargs=3, metavar=("NAME", "WEBSITE", "PARENT_QID"), default=None,
                   help="Also a unit with no Wikidata item: its name, its website, and its parent's Q-ID")
    u.add_argument("--provider", choices=config.PROVIDERS, default=None,
                   help="Run one AI alone. Default: Anthropic, then OpenAI, then Gemini")
    u.add_argument("--max-searches", type=positive_int, default=None,
                   help="Web searches per request (Anthropic and OpenAI). Default: 5")
    u.add_argument("--no-fetch", action="store_true", help="Do not fetch and save the cited pages")
    u.add_argument("--sample", type=positive_int, default=None,
                   help="Sample number (1, 2, ...) for repeated runs: each sample is its own call and cache file")
    u.add_argument("--debug", action="store_true", help="Enable debug logging")

    # harvest subcommand
    h = sub.add_parser("harvest", help="Fetch all U.S. universities to JSON")

    s = sub.add_parser("snapshot", help="Save what Wikidata has below a university")
    s.add_argument("university_qids", nargs="*", help="Q-IDs to snapshot (e.g. Q49210)")
    s.add_argument("--all", action="store_true",
                   help="Every university in gs://academiabot/universities_us_tier1.json")
    s.add_argument("--run-id", default=None,
                   help="Fixed run id. A restart with the same id skips finished universities")

    args = parser.parse_args()

    if args.command == "discover":
        if args.debug:
            logging.basicConfig(level=logging.DEBUG, force=True)
        if args.llm_model:
            config.LLM_MODEL = args.llm_model
        config.ONLY_PROVIDER = args.provider
        from wikidata_discover.batch import is_qid
        bad = [q for q in args.university_qids if not is_qid(q)]
        if bad:
            raise SystemExit("discover: give Q-IDs such as Q49210. Bad: " + ", ".join(bad))
        if (args.expand or args.no_search or args.decide != "choose" or args.replay_searches) and args.depth != 2:
            raise SystemExit("discover: --expand, --no-search, --decide, and --replay-searches need --depth 2. "
                             "Nothing was run.")
        if args.replay_searches and args.no_search:
            raise SystemExit("discover: --replay-searches and --no-search do not go together. Nothing was run.")
        if (args.replay or args.strict) and args.depth != 2:
            raise SystemExit("discover: --replay and --strict need --depth 2. Nothing was run.")
        if args.strict and not args.replay:
            raise SystemExit("discover: --strict needs --replay RUN_ID. Nothing was run.")
        if args.live_register and not args.replay:
            raise SystemExit("discover: --live-register needs --replay RUN_ID. Nothing was run.")
        if args.replay and args.no_search:
            raise SystemExit("discover: --replay and --no-search do not go together. Nothing was run.")
        if args.apply_rules and args.depth != 2:
            raise SystemExit("discover: --apply-rules needs --depth 2. Nothing was run.")
        if args.extract and args.depth != 2:
            raise SystemExit("discover: --extract needs --depth 2. Nothing was run.")
        if args.depth == 2:
            setup = extract_setup_from(args)
            hierarchy_with_run_log(args.university_qids, sys.argv[1:], depth=2, expand=args.expand,
                                   search=not args.no_search, decide=args.decide,
                                   replay_searches=args.replay_searches, extract_setup=setup,
                                   replay_run=args.replay, strict=args.strict, apply_rules=args.apply_rules,
                                   live_register=args.live_register)
        else:
            discover_with_run_log(args.university_qids, sys.argv[1:])

    elif args.command == "subunits":
        from wikidata_discover.batch import is_qid
        bad = [q for q in args.unit_qids if not is_qid(q)]
        if bad:
            raise SystemExit("subunits: give Q-IDs such as Q770467. Bad: " + ", ".join(bad))
        if not args.unit_qids and not args.no_item:
            raise SystemExit("subunits: give Q-IDs, or --no-item NAME WEBSITE PARENT_QID")
        if args.no_item and (not is_qid(args.no_item[2]) or not args.no_item[1].startswith(("http://", "https://"))):
            raise SystemExit("subunits --no-item: give a name, a website that starts with http, and a parent Q-ID")
        if args.debug:
            logging.basicConfig(level=logging.DEBUG, force=True)
        config.ONLY_PROVIDER = args.provider
        if args.max_searches is not None:
            llm_helpers.SUBUNIT_MAX_SEARCHES = args.max_searches
        llm_helpers.SUBUNIT_SAMPLE = args.sample
        extra = {"no_item": tuple(args.no_item)} if args.no_item else {}
        subunits_with_run_log(args.unit_qids, sys.argv[1:], fetch_pages=not args.no_fetch, **extra)

    elif args.command == "harvest":
        fetch_us_universities()

    elif args.command == "snapshot":
        snapshot_command(args, sys.argv[1:])
