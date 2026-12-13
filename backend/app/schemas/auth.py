from marshmallow import Schema, fields, validate, EXCLUDE

class LoginSchema(Schema):
    email = fields.Email(required=True)
    password = fields.String(required=True)
    remember_me = fields.Boolean(load_default=False)

class ForgotPasswordSchema(Schema):
    email = fields.Email(required=True)

class ResetPasswordSchema(Schema):
    token = fields.String(required=True)
    new_password = fields.String(required=True, validate=validate.Length(min=6))

class RefreshTokenSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    refresh_token = fields.String(required=False, load_default=None)


class VerifyLoginOtpSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    otp_session_id = fields.String(required=True, validate=validate.Length(min=1))
    otp = fields.String(required=True, validate=validate.Regexp(r"^\d{6}$", error="OTP must be 6 digits"))


class CompleteApprovedOtpSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    otp_session_id = fields.String(required=True, validate=validate.Length(min=1))
    approval_secret = fields.String(required=True, validate=validate.Length(min=1))


class CancelLoginOtpSchema(CompleteApprovedOtpSchema):
    pass
