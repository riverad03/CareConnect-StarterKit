output "case_function_arn" {
  description = "Module 08's write function invokes this when a patient confirms a benefits case."
  value       = aws_lambda_function.case.arn
}

output "case_function_name" {
  value = aws_lambda_function.case.function_name
}

output "secret_arn" {
  description = "Put {instance_url, username, password} here (see the README)."
  value       = local.secret_arn
}
