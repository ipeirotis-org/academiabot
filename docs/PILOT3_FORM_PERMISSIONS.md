# Pilot 3 web form: what Panos must do before it can go online

The form (`wikidata_discover/annotation_form.py`) runs on this computer only today. Two permissions are
missing before it can run on Cloud Run for Prolific and Time Etc workers. Our service account
(`claude-agent@`) cannot grant either one. Nothing is deployed until Panos answers.

## Permission 1: public access to the form

Prolific workers open the form without a Google account, so the service must allow `allUsers`. Our
account has `roles/run.developer`, which cannot change a service's access (it needs
`run.services.setIamPolicy`, in `roles/run.admin`).

After we deploy the service as private, Panos runs:

```bash
gcloud run services add-iam-policy-binding academiabot-annotation-form \
  --region=us-east1 --member=allUsers --role=roles/run.invoker --project=wikidata-academia
```

If this fails with "One or more users named in the policy do not belong to a permitted customer", an
organization policy (`iam.allowedPolicyMemberDomains`) blocks public access. Check it with:

```bash
gcloud resource-manager org-policies describe iam.allowedPolicyMemberDomains --project=wikidata-academia --effective
```

An organization policy administrator must then allow an exception for this project.

## Permission 2: the form's own service account and bucket

The form must not run as `claude-agent@`, which can read the API keys and every bucket. It needs its own
account that can only add answer files to its own bucket. Our account cannot create service accounts or
buckets. Panos runs:

```bash
gcloud iam service-accounts create annotation-form \
  --display-name="Pilot 3 annotation form" --project=wikidata-academia
gcloud storage buckets create gs://academiabot-annotations \
  --location=us-east1 --uniform-bucket-level-access --project=wikidata-academia
gcloud storage buckets add-iam-policy-binding gs://academiabot-annotations \
  --member=serviceAccount:annotation-form@wikidata-academia.iam.gserviceaccount.com \
  --role=roles/storage.objectCreator
gcloud storage buckets add-iam-policy-binding gs://academiabot-annotations \
  --member=serviceAccount:annotation-form@wikidata-academia.iam.gserviceaccount.com \
  --role=roles/storage.objectViewer
```

`objectCreator` can add files but cannot replace or delete them, so a saved answer can never change.
`objectViewer` lets the form read the saved sessions again after a restart.

## What we do after both permissions exist

1. Copy only `annotation_sheet.csv` and `INSTRUCTIONS.md` of the screening and of r4 into the image. Never
   copy an `internal/` folder: it holds the answer key.
2. Deploy as private, with one instance (the form keeps its state in memory):
   `--service-account=annotation-form@wikidata-academia.iam.gserviceaccount.com --no-allow-unauthenticated
   --max-instances=1`, environment `FORM_BUCKET=academiabot-annotations`, `FORM_SCREENING`, `FORM_MAIN`,
   `FORM_BATCH_SIZE`, `FORM_CODE_SCREENING`, `FORM_CODE_MAIN` (the codes come from the Prolific study).
3. Test it with an identity token. Then Panos runs the command in Permission 1.

## Note on logs

The form stores no IP address. Cloud Run's own request log still records the address of each request
and keeps it for 30 days. Say so in the Prolific study description, or ask Panos to shorten the log
retention.
