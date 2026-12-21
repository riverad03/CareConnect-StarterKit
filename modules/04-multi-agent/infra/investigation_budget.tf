# ----------------------------------------------------------------- an optional monthly budget for this module
#
# Off unless investigation.monthly_budget_usd and investigation.budget_alert_email are both set (the default is null: no budget, no cost,
# nothing created). AWS Budgets filters by the module's cost allocation tag. The tag has to be ACTIVATED as a cost allocation tag in
# Billing (Cost allocation tags, user-defined; the tag key careconnect:module) and takes about 24 hours; until then the budget sees no
# cost. Everything the module deploys carries the tag (the provider's default tags). The email gets an alert at 80% of the limit
# (actual spend) and at 100% (actual spend). The budget only tells someone; it stops nothing.
locals {
  investigation_budget = local.inv && var.investigation_monthly_budget_usd != null && var.investigation_budget_alert_email != null
}
resource "aws_budgets_budget" "investigation" {
  count        = local.investigation_budget ? 1 : 0
  name         = "${local.prefix}-investigation-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.investigation_monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  cost_filter {
    name   = "TagKeyValue"
    values = [format("user:careconnect:module$%s", local.module)]
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.investigation_budget_alert_email]
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.investigation_budget_alert_email]
  }
  tags = {
    "project"            = "careconnect"
    "careconnect:module" = local.module
  }
}
