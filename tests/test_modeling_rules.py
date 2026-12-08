"""One test per rule of docs/MODELING_RULES.md (week 7)."""
from wikidata_discover import modeling_rules as mr
from wikidata_discover.modeling_rules import HELD


def test_rule1_scope_school_in_museum_and_library_out():
    assert mr.scope("Stern School of Business")[0] == "yes"
    assert mr.scope("Grey Art Gallery")[0] == "no"
    assert mr.scope("Elmer Holmes Bobst Library")[0] == "no"


def test_q6_centers_institutes_labs_and_minors_are_out_decided_with_panos():
    for name in ("Center for Data Science", "Music and Audio Research Laboratory", "Furman Center",
                 "Institute of Fine Arts", "Minor in Political Science", "Brain Lab"):
        out, why = mr.scope(name)
        assert out == "no" and "Q6" in why and "Decided with Panos, 2026-12-08" in why and "to confirm" not in why
    # a whole word only: "Labor" is not a lab, "Minority" is not a minor
    assert mr.scope("Department of Labor Studies")[0] == "yes"
    assert mr.scope("Program in Minority Health")[0] == "yes"
    assert mr.RULES["1_centers"]["status"] == "decided"


def test_rule2_types_and_never_a_department_as_school():
    assert mr.check_type("department")[0]
    assert not mr.check_type("faculty")[0]
    assert not mr.check_type("program", level_kind="school")[0]


def test_rule3_department_needs_all_three_tests_not_the_name():
    assert mr.department_or_program(True, True, True)[0] == "department"
    # Stanford's "Department of Environmental Health and Safety": no faculty, no field.
    assert mr.department_or_program(True, False, True)[0] == "other"


def test_rule4_no_own_faculty_is_a_program_and_unknown_is_held():
    assert mr.department_or_program(False)[0] == "program"
    assert mr.department_or_program(None)[0] == HELD


def test_rule5_campus_country_from_own_page_never_from_parent():
    us = {"label": "United States", "source": "nyu.edu"}
    assert mr.campus_country(None, parent_country=us)[0] is None
    china = {"label": "China", "source": "https://shanghai.nyu.edu/"}
    assert mr.campus_country(china, parent_country=us)[0] == china


def test_rule6_offices_are_out_of_scope():
    for name in ("Office of the Registrar", "Student Services", "Career Services"):
        out, why = mr.scope(name)
        assert out == "no" and "office" in why


def test_rule7_endowed_chair_is_not_a_unit():
    assert mr.scope("King Philanthropies Professorship", p31=["Q1363750"])[0] == "no"


def test_rule8_renamed_unit_is_held():
    out, why = mr.renamed("Penn State Graduate School", "J. Jeffrey and Ann Marie Fox Graduate School",
                          ["Penn State Graduate School"])
    assert out == HELD and "10.9" in why
    assert mr.renamed("Stern", "Stern")[0] == "same"


def test_rule9_1_same_name_departments_stay_separate():
    stern = {"name": "Department of Economics", "unit_type": "department", "parent_ids": ["stern"]}
    cas = {"name": "Department of Economics", "unit_type": "department", "parent_ids": ["cas"]}
    same, why = mr.same_unit(stern, cas)
    assert not same and "9.1" in why
    tandon = {"name": "Department of Mathematics", "unit_type": "department", "parent_ids": ["tandon"]}
    courant = dict(tandon, parent_ids=["cas"], qid="Q101027501")
    assert not mr.same_unit(tandon, courant)[0]


def test_q1_same_qid_is_one_unit_only_when_the_evidence_agrees():
    cas = {"name": "Department of Anthropology", "parent_ids": ["cas"], "qid": "Q101027482",
           "website": "https://as.nyu.edu/departments/anthropology.html", "source_url": "https://as.nyu.edu/x"}
    gsas = dict(cas, parent_ids=["gsas"], website="as.nyu.edu/departments/anthropology.html/",
                source_url="https://gsas.nyu.edu/programs.html")
    same, why = mr.same_unit(cas, gsas)
    assert same and "same website" in why
    # Furman Center: one QID, no shared website or source page: separate, flagged
    a = {"name": "Furman Center", "parent_ids": ["wagner"], "qid": "Q594306",
         "source_url": "https://wagner.nyu.edu/impact/centers"}
    b = {"name": "Furman Center", "parent_ids": ["law"], "qid": "Q594306", "source_url": "https://www.law.nyu.edu/centers"}
    same, why = mr.same_unit(a, b)
    assert not same and "Q1" in why


def test_q1_evidence_components_chain_and_keep_tandon_apart_from_courant():
    math = [
        {"website": "https://as.nyu.edu/departments/mathematics.html", "source_url": "https://as.nyu.edu/d"},  # CAS
        {"website": "https://as.nyu.edu/departments/mathematics.html", "source_url": "https://gsas.nyu.edu/p"},  # GSAS
        {"website": "https://math.nyu.edu/", "source_url": "https://www.nyu.edu/courant"},  # Courant
        {"website": "https://engineering.nyu.edu/academics/departments/mathematics",
         "source_url": "https://engineering.nyu.edu/academics/departments"},  # Tandon
        {"website": "", "source_url": "https://as.nyu.edu/d"},  # FAS: chained through CAS's source page
    ]
    assert mr.evidence_components(math) == [[0, 1, 4], [2], [3]]
    assert mr.evidence_agrees({"website": ""}, {"website": ""}) is None
    assert mr.norm_url("HTTPS://www.Cas.nyu.edu/?a=1#x") == "cas.nyu.edu"


def test_rule9_2_unit_that_is_the_university_is_left_out():
    out, why = mr.scope("Alaska Bible College", university_name="Alaska Bible College")
    assert out == "no" and "9.2" in why
    assert mr.scope("X", unit_qid="Q4708506", university_qid="Q4708506")[0] == "no"


def test_rule9_3_college_and_campus_are_two_units():
    college = {"name": "Constantin College", "unit_type": "school", "parent_ids": ["ud"]}
    campus = {"name": "Constantin College", "unit_type": "campus", "parent_ids": ["ud"]}
    same, why = mr.same_unit(college, campus)
    assert not same and "9.3" in why


def test_rule9_4_canonical_qid_sitelink_then_statements_then_lower_number():
    uams = [{"qid": "Q101024194", "sitelinks": 0, "statements": 9},
            {"qid": "Q7863741", "sitelinks": 1, "statements": 5}]
    assert mr.canonical_qid(uams) == ("Q7863741", "has a Wikipedia sitelink")
    assert mr.canonical_qid([{"qid": "Q5", "statements": 3}, {"qid": "Q9", "statements": 8}])[0] == "Q9"
    assert mr.canonical_qid([{"qid": "Q9", "statements": 3}, {"qid": "Q5", "statements": 3}]) == ("Q5", "lower Q-number")


def test_rule9_4_identity_needs_evidence_never_a_name_and_never_college_with_hospital():
    a = {"qid": "Q1", "parents": ["Q941298"], "website": "https://medicine.uams.edu/"}
    assert mr.same_item_evidence(a, dict(a, qid="Q2"))
    assert mr.same_item_evidence(a, {"qid": "Q2", "parents": ["Q941298"]}) == []
    assert mr.same_item_evidence({"qid": "Q1", "isni": ["0000 1"]}, {"qid": "Q2", "isni": ["0000 1"]})
    assert mr.same_item_evidence(dict(a, kind="college"), dict(a, qid="Q2", kind="hospital")) == []


def test_rule9_5_wrong_p31_is_reported_and_type_comes_from_name():
    why = mr.p31_conflict("College of Natural and Agricultural Sciences", ["faculty"])
    assert "school" in why and "faculty" in why  # UC Riverside, A1-141
    assert mr.p31_conflict("New York University Faculty of Arts and Science", ["faculty"]) is None
    why = mr.p31_conflict("New York University Department of Accounting", ["business school"])
    assert "department" in why and "report" in why
    assert mr.type_from_name("Eugene Constantin Campus") == "campus"


def test_q2_joint_unit_one_p749_to_each_parent_normal_rank_no_qualifiers():
    wagner = {"node_id": "n1", "name": "Furman Center", "qid": "Q594306", "parent_ids": ["wagner"]}
    law = {"node_id": "n2", "name": "Furman Center", "qid": "Q594306", "parent_ids": ["law"]}
    joined = mr.join_units([wagner, law])
    assert joined["parent_ids"] == ["wagner", "law"] and joined["joined_node_ids"] == ["n1", "n2"]
    assert [(l["rank"], l["qualifiers"]) for l in joined["parent_links"]] == [("normal", {}), ("normal", {})]
    single = mr.parent_links_for(["stern"])
    assert single[0]["kind"] == "single" and single[0]["rank"] == "normal" and single[0]["qualifiers"] == {}
    assert all(r["rank"] == "normal" for r in mr.PARENT_LINK_RULES.values())


def test_q3_parent_in_other_university_is_allowed_with_normal_rank():
    links = mr.parent_links_for(["root", "Q2034790/root"])
    assert [l["kind"] for l in links] == ["joint_same_university", "other_university"]
    assert all(l["rank"] == "normal" and HELD not in str(l) for l in links)


def test_q6_campus_links_are_optional():
    assert mr.parent_links_for(["root"], unit_type="campus")[0]["optional"] is True
    assert "optional" not in mr.parent_links_for(["root"], unit_type="school")[0]


def test_q4_school_evidence_school_page_lists_it_or_own_page_names_school():
    dept = {"name": "Department of Accounting", "aliases": ["NYU Department of Accounting"],
            "website": "https://www.stern.nyu.edu/faculty/academic-departments/accounting"}
    stern = {"name": "Stern School of Business", "aliases": ["NYU Stern"], "website": "https://www.stern.nyu.edu/",
             "source_url": "https://www.nyu.edu/schools"}
    listing = {"url": "https://www.stern.nyu.edu/faculty/academic-departments", "outcome": "ok",
               "text": "Academic Departments: Department of Accounting, Finance", "meta": ""}
    assert "lists 'Department of Accounting'" in mr.school_evidence(dept, stern, [listing])
    # the same words on a page that is not the school's prove nothing
    other = dict(listing, url="https://allnyu.nyu.edu/")
    assert mr.school_evidence(dept, stern, [other]) is None
    # the department's own page names the school, here only in its og:site_name metadata
    own = {"url": "https://www.stern.nyu.edu/faculty/academic-departments/accounting/about", "outcome": "ok",
           "text": "Welcome", "meta": "NYU Stern"}
    no_web = dict(stern, website=None)
    assert "names 'NYU Stern'" in mr.school_evidence(dept, no_web, [own])
    # a page that was not saved is no evidence
    assert mr.school_evidence(dept, stern, [dict(listing, outcome="http_error")]) is None
    # a school whose website is the university's home page has no pages of its own by host
    home = dict(stern, website="https://www.nyu.edu/", source_url=None)
    page = dict(listing, url="https://www.nyu.edu/somewhere")
    assert mr.school_evidence(dept, home, [page], university_website="https://www.nyu.edu") is None


def test_q4_department_attached_to_university_proposes_school_link_only_with_evidence():
    assert mr.attached_to_university(["Q770467"], "Q49210", "department") is None
    assert mr.attached_to_university(["Q49210"], "Q49210", "school") is None
    yes = mr.attached_to_university(["Q49210"], "Q49210", "department", "Stern", "the school's saved page lists it")
    assert yes.startswith("propose P749 to Stern") and "keep the existing P749" in yes
    no = mr.attached_to_university(["Q49210"], "Q49210", "department", "Stern", None)
    assert no.startswith("check:") and "no P749 to the school is proposed" in no
    assert "no school is known" in mr.attached_to_university(["Q49210"], "Q49210", "department")
    assert HELD not in yes + no


def test_url_under():
    assert mr.url_under("https://as.nyu.edu/departments/anthropology/people.html",
                        "https://as.nyu.edu/departments/anthropology.html")
    assert mr.url_under("https://www.stern.nyu.edu/a", "https://stern.nyu.edu/")
    assert not mr.url_under("https://stern.nyu.edu.evil.com/a", "https://stern.nyu.edu/")
    assert not mr.url_under("https://nyu.edu/a", None)


def test_every_rule_has_a_status():
    assert {r["status"] for r in mr.RULES.values()} <= {"decided", "proposed", "open"}
    decided = {k for k, r in mr.RULES.items() if r["status"] == "decided"}
    assert {"9_1_same_name_other_school", "9_4_wikidata_duplicates", "10_1_joint_unit", "10_3_several_parents",
            "10_4_two_universities", "10_6_attached_to_university", "10_8_study_away"} <= decided
    assert {k for k, r in mr.RULES.items() if r["status"] == "open"} == {
        "4_program_unclear", "8_renamed", "8_typo", "10_5_faculty_level"}


def test_a_field_of_study_named_after_a_museum_or_library_is_in_scope():
    assert mr.scope("Museum Studies")[0] == "yes"
    assert mr.scope("School of Library and Information Science")[0] == "yes"
    assert mr.scope("Grey Art Gallery")[0] == "no"


def test_q6_extended_observatories_facilities_and_shops_are_out_decided_with_panos():
    for name in ("Palomar Observatory", "Caltech Optical Observatories (COO)", "Liquid NMR Facility",
                 "Electron Paramagnetic Resonance (EPR) Facility", "Glass Shop", "Machine Shop"):
        out, why = mr.scope(name)
        assert out == "no" and "Q6" in why and "Decided with Panos, 2026-12-08" in why and "observatory" in why, name
    # whole words only: a workshop or a shopping street is not a shop
    assert mr.scope("Writing Workshop Program")[0] == "yes"
    assert mr.scope("Department of Economics")[0] == "yes"


def test_q6_extended_an_other_unit_on_a_service_center_page_is_a_facility():
    page = "https://cce.caltech.edu/research/service-centers"
    assert mr.facility_by_page("other", [page, None])                     # "Mass Spectrometry"
    assert mr.facility_by_page("other", ["https://www.pma.caltech.edu/facilities"])
    assert not mr.facility_by_page("department", [page])                  # only units typed "other"
    assert not mr.facility_by_page("other", ["https://cce.caltech.edu/research/chemical-engineering"])
    assert not mr.facility_by_page("other", ["https://facilities.tu.edu/"])  # a host name is not a page path
