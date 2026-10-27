variable "aws_region" {
  type        = string
  description = "AWS region"
  default     = "us-east-1"
}

variable "project_name" {
  type        = string
  description = "Project name"
  default     = "toolforge"
}

variable "environment" {
  type        = string
  description = "Environment"
  default     = "production"
}
