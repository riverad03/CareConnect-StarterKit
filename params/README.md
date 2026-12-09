# Parameters

One parameters file per deployment retargets CareConnect to a Genesys org and AWS account without source edits. The schema and `example.yaml` are committed; your own parameters files are git-ignored.

Secrets never go in a parameters file. Store them in AWS Secrets Manager and reference them by name.
