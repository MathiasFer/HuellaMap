output "gateway_public_alb_dns_name" {
  value = module.load_balancer.load_balancer_dns_name
}
output "ecr_repository_urls" {
  value = module.ecr.repository_urls
}
output "data_security_group_id" {
  value = module.security.data_security_group_id
}
output "frontend_bucket" {
  value = module.frontend_s3.bucket_id
}
