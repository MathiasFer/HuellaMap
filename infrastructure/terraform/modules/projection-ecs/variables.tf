variable "service" {
  type = string
}
variable "name" {
  type = string
}
variable "region" {
  type = string
}
variable "config" {
  type = object({
    image_digest         = string
    execution_role_arn   = string
    database_user        = string
    database_secret_arn  = string
    kafka_bootstrap      = string
    cors_origins         = set(string)
    desired_count        = number
    cpu                  = number
    memory               = number
    elasticsearch_url    = optional(string)
    elasticsearch_user   = optional(string)
    elasticsearch_secret = optional(string)
    elasticsearch_ca_arn = optional(string)
    elasticsearch_port   = optional(number, 9200)
  })
}
variable "repository_url" {
  type = string
}
variable "vpc_id" {
  type = string
}
variable "subnet_ids" {
  type = list(string)
}
variable "origin_listener_arn" {
  type = string
}
variable "origin_sg_id" {
  type = string
}
variable "paths" {
  type = set(string)
}
variable "issuer" {
  type = string
}
variable "rds_host" {
  type = string
}
variable "rds_sg_id" {
  type = string
}
variable "data_sg_id" {
  type = string
}
variable "kafka_port" {
  type = number
}
variable "tags" {
  type = map(string)
}
variable "cluster_arn" {
  type = string
}
