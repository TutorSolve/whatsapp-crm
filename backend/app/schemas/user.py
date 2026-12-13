from marshmallow import Schema, fields, validate, EXCLUDE

class CreateUserSchema(Schema):
    full_name = fields.String(required=True, validate=validate.Length(min=2))
    email = fields.Email(required=True)
    password = fields.String(required=True, validate=validate.Length(min=6))
    role = fields.String(required=True, validate=validate.OneOf(["ADMIN", "MANAGER", "AGENT"]))


class FcmTokenSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    fcm_token = fields.String(required=True, validate=validate.Length(min=1))
