output "bucket_name" {
  value = aws_s3_bucket.watchdog_data.id
}

output "bucket_arn" {
  value = aws_s3_bucket.watchdog_data.arn
}
