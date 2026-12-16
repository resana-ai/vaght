"""Every table of the product; importing this package registers them all on ``Base.metadata``."""

from vaght_api.models import booking, hosting, ops, platform  # noqa: F401
