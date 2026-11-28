data "aws_caller_identity" "current" {}

resource "terraform_data" "account_guard" {
  input = "${data.aws_caller_identity.current.account_id}:${var.expected_account_id}"

  lifecycle {
    precondition {
      condition = (
        can(regex("^[0-9]{12}$", var.expected_account_id)) &&
        data.aws_caller_identity.current.account_id == var.expected_account_id
      )
      error_message = "AWS account mismatch: the active credentials belong to account ${data.aws_caller_identity.current.account_id} but expected_account_id is ${var.expected_account_id}. Renew or switch the AWS Academy credentials before continuing."
    }
  }
}
