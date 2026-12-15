"""Parse saved vehicle descriptions without storing plate identifiers."""

import re


def vehicle_parts(description: str):
    return re.fullmatch(
        r"(?P<plate>[A-Z0-9+/-]+) \((?P<state>[A-Z]{2})\) - (?P<name>.+)",
        " ".join(description.split()),
    )


def matches_vehicle(description: str, vehicle: str) -> bool:
    name = " ".join(vehicle.split())
    match = vehicle_parts(description)
    return " ".join(description.split()) == name or bool(match and match["name"] == name)


def may_overlap(left: str, right: str) -> bool:
    def keys(value):
        clean = " ".join(value.split())
        parts = vehicle_parts(clean)
        labels = {clean.casefold()}
        if parts:
            labels.add(parts["name"].casefold())
            labels.add((parts["state"], parts["plate"]))
        return labels

    return bool(keys(left) & keys(right))
