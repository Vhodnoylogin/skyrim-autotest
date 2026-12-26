"""Shared actor and save requests, independent of any mod-specific adapter."""
import re

from . import actor_domain, fixture_actors
from .interactive_bindings import BindingError

DOMAINS = {"actor-fixture", "actor-fixture-identity", "save-state"}


def _text(value, label, *, empty=False):
    try:
        valid = isinstance(value, str) and (empty or bool(value)) and len(value.encode("utf-8")) <= 512 and "\0" not in value
    except UnicodeError:
        valid = False
    if not valid: raise BindingError(label + " requires bounded explicit UTF-8 text")
    return value


def _tag(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,79}", value):
        raise BindingError("An exact bounded fixture/snapshot identifier is required")
    return value


def _actor(value):
    if type(value) is not dict or set(value) != {"fixtureTag"}: raise BindingError("Actor requires only fixtureTag")
    return _tag(value["fixtureTag"])


def _once(value):
    return type(value) is int and value == 1


def validate(operation, req):
    if type(req) is not dict or not isinstance(req.get("domain"), str) or req["domain"] not in DOMAINS:
        return False
    domain, action = req["domain"], req.get("action")
    read = domain == "actor-fixture-identity" or (domain == "save-state" and action is None)
    if operation != ("world.read" if read else "object.perform"):
        raise BindingError("Wrong operation for fixture domain")
    required, optional = {"domain"}, set()
    if domain == "actor-fixture":
        required |= {"action", "actor", "base", "placement", "persistence", "maximumCreations"}
        if (action != "create" or req.get("persistence") != "save-load-witness-required" or
                type(req.get("maximumCreations")) is not int or req["maximumCreations"] not in (2, 6, 12)):
            raise BindingError("Only explicitly bounded persistent six/twelve-actor fixtures are supported")
        base = req.get("base")
        if type(base) is not dict or set(base) != {"plugin", "formId"}: raise BindingError("Exact plugin/local base record required")
        _text(base["plugin"], "base plugin"); actor_domain.form(base["formId"])
        if int(base["formId"], 16) > 0xffffff: raise BindingError("Base formId is a plugin-local identity")
        placement = req.get("placement")
        if (type(placement) is not dict or set(placement) not in ({"forwardGameUnits", "rightGameUnits"},
                {"forwardGameUnits", "rightGameUnits", "basis"})
                or "basis" in placement and placement["basis"] != fixture_actors.FIXED_BASIS):
            raise BindingError("Exact relative offsets and a supported placement basis required")
        actor_domain.bounded(placement["forwardGameUnits"], 0, 1000); actor_domain.bounded(placement["rightGameUnits"], -1000, 1000)
    elif domain == "actor-fixture-identity": required.add("actor")
    elif domain == "save-state":
        required.add("saveLabel"); _tag(req.get("saveLabel"))
        if action == "save-disposable-once":
            required |= {"action", "actors", "scope", "maximumSaves"}
            actors = req.get("actors")
            if (req.get("scope") != "current-temporary-profile" or not _once(req.get("maximumSaves"))
                    or type(actors) is not list or len(actors) not in (2, 6)):
                raise BindingError("Exactly one owned disposable two/six-actor save is supported")
            if len({_tag(tag) for tag in actors}) != len(actors):
                raise BindingError("Disposable save requires distinct actor tags")
        elif action == "load-owned-disposable-once":
            required |= {"action", "maximumLoads", "processRestart"}
            if not _once(req.get("maximumLoads")) or req.get("processRestart") is not False: raise BindingError("Exactly one same-process owned load is supported")
        elif action is not None: raise BindingError("Unknown save-state action")
    if "actor" in required: _actor(req.get("actor"))
    if not required <= set(req) or set(req) - required - optional: raise BindingError("Unknown or missing fields in fixture request")
    return True
