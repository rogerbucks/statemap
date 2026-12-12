resource "aws_lb" "front" {
  name     = "ledger-front"
  internal = false
}

resource "aws_lb_listener" "plain" {
  load_balancer_arn = aws_lb.front.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.admin.arn
  }
}

resource "aws_lb_listener" "secure" {
  load_balancer_arn = aws_lb.front.arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = var.certificate_arn
}

resource "aws_apigatewayv2_route" "export" {
  api_id             = aws_apigatewayv2_api.admin.id
  route_key          = "GET /admin/export"
  authorization_type = "NONE"
  target             = "integrations/${aws_apigatewayv2_integration.admin.id}"
}

resource "aws_apigatewayv2_route" "audit" {
  api_id             = aws_apigatewayv2_api.admin.id
  route_key          = "GET /admin/audit"
  authorization_type = "NONE"
  target             = "integrations/${aws_apigatewayv2_integration.admin.id}"
}
