resource "aws_route53_zone" "lab" {
  name = "${local.name}.release.local"
}

resource "aws_dynamodb_table" "lab" {
  name         = "${local.name}-journal"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "service"

  attribute {
    name = "service"
    type = "S"
  }
}

output "zone_id" {
  value = aws_route53_zone.lab.zone_id
}

output "zone_name" {
  value = aws_route53_zone.lab.name
}

output "table_name" {
  value = aws_dynamodb_table.lab.name
}
