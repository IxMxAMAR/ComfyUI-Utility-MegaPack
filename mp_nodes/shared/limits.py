"""Size limits for integer math in expressions and templates."""

from jinja2.sandbox import SandboxedEnvironment

_MAX_BITS = 100_000


def check_power(a, b) -> None:
    if isinstance(a, int) and isinstance(b, int) and a.bit_length() * b > _MAX_BITS:
        raise ValueError("power result is too large")


def check_product(a, b) -> None:
    if isinstance(a, int) and isinstance(b, int) and a.bit_length() + b.bit_length() > _MAX_BITS:
        raise ValueError("product is too large")


class LimitedSandboxedEnvironment(SandboxedEnvironment):
    """Jinja2 sandbox that refuses powers and products with huge integer results."""

    intercepted_binops = frozenset(["**", "*"])

    def call_binop(self, context, operator, left, right):
        (check_power if operator == "**" else check_product)(left, right)
        return super().call_binop(context, operator, left, right)
