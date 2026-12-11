locals {
  rds_pilot_address    = one(module.postgres_rds[*].address)
  rds_pilot_secret_arn = "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/huellamap/qa/rds/pilot"
  rds_ca_mount = {
    sourceVolume  = "rds-ca"
    containerPath = "/run/rds-ca"
    readOnly      = true
  }
  rds_ca_init_container = {
    name       = "rds-ca-init"
    image      = "docker.io/library/python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612"
    essential  = false
    entryPoint = ["python", "-c"]
    command = [<<-PY
      import pathlib
      import ssl
      import urllib.request
      with urllib.request.urlopen("https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem", timeout=20) as response:
          ca = response.read(1000000)
      ssl.create_default_context(cadata=ca.decode("ascii"))
      pathlib.Path("/run/rds-ca/rds.pem").write_bytes(ca)
    PY
    ]
    mountPoints = [merge(local.rds_ca_mount, { readOnly = false })]
  }
  rds_pilot_dependency      = [{ containerName = "rds-ca-init", condition = "SUCCESS" }]
  local_postgres_dependency = [{ containerName = "postgres", condition = "HEALTHY" }]
  rds_pilot_jdbc            = "jdbc:postgresql://${coalesce(local.rds_pilot_address, "unconfigured.invalid")}:5432"
  rds_pilot_jdbc_tls        = "?sslmode=verify-full&sslrootcert=/run/rds-ca/rds.pem&connectTimeout=5"
}
