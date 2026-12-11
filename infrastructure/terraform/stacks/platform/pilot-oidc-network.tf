resource "aws_vpc_security_group_ingress_rule" "identity_pilot_from_reports" {
  count                        = local.identity_pilot_https ? length(aws_security_group.reports_real_pilot) : 0
  security_group_id            = aws_security_group.identity_pilot[count.index].id
  referenced_security_group_id = aws_security_group.reports_real_pilot[count.index].id
  description                  = "Reports pilot to the private TLS Keycloak issuer"
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_vpc_security_group_egress_rule" "reports_real_pilot_oidc" {
  count                        = local.identity_pilot_https ? length(aws_security_group.reports_real_pilot) : 0
  security_group_id            = aws_security_group.reports_real_pilot[count.index].id
  referenced_security_group_id = aws_security_group.identity_pilot[count.index].id
  description                  = "Reports pilot to the private TLS Keycloak issuer"
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}
