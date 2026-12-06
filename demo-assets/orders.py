"""Order export helpers."""

import rapidjson


def export_orders(orders):
    return rapidjson.dumps({"orders": orders})
