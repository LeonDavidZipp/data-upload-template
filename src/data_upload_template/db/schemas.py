import dataframely as dy


class BaseSchema(dy.Schema):
    """Base class for all schemas, so check_all_in_sync can find them."""


class TimestampSchema(BaseSchema):
    created_at = dy.Datetime(nullable=False)
    updated_at = dy.Datetime(nullable=False)
