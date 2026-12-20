# ----------------------------------------------------------------- the investigation's application inference profile
#
# An application inference profile that copies the investigation model (investigation.model_id, else ai.model_id). The investigator and the
# verifier call the profile's ARN instead of the model ID, so Cost Explorer and the AWS/Bedrock metrics show what the investigation costs,
# apart from every other Bedrock call. The two tags below must be activated as cost allocation tags in the Billing console before Cost
# Explorer groups by them (about 24 hours). Nothing patient-facing uses it: the specialist's explanation keeps ai_model_id.
# Created only when the investigation is on. IAM allows the profile and, as before, the model it copies (investigation_iam.tf).
resource "aws_bedrock_inference_profile" "investigation" {
  count       = local.inv ? 1 : 0
  name        = "${local.prefix}-investigation"
  description = "CareConnect module 04 evidence investigation: the investigator and the verifier."
  model_source {
    copy_from = local.investigation_profile_source
  }
  tags = {
    "careconnect:module"  = local.module
    "careconnect:purpose" = "investigation"
  }
}
