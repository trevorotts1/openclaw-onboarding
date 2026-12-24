"""Offline visitor ingress plan. Nothing in this module installs or activates it."""
import argparse
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from isolation import private

PATH = "/api/ad-to-text/visits"
BASE = PATH.removesuffix("/visits")
MAX_BODY = 512
MAX_CONNECTIONS = 16
READ_SECONDS = 3
UPSTREAM_SECONDS = 5
WINDOW_SECONDS = 10
PER_ADDRESS = 12
PER_INSTALLATION = 120
DEFAULT_PORT = "8763"


def require(value):
    if not value:
        raise ValueError("Invalid visitor ingress settings")


def host(value):
    require(isinstance(value, str) and 0 < len(value) <= 253)
    labels = value.split(".")
    require(len(labels) >= 2 and re.search("[a-z]", labels[-1]))
    require(all(re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in labels))
    require(labels[-1] != "localhost")
    return value


def origin_host(value):
    name = host(urlsplit(value).hostname)
    require(value == "https://" + name)
    return name


def port(value):
    require(isinstance(value, str) and re.fullmatch("[1-9][0-9]{3,4}", value))
    require(1024 < int(value) <= 65535)
    return int(value)


def visit_settings(profile, central, custom):
    """The service host and origin must come from the approved profile only."""
    relay = host(urlsplit(profile["publicBase"]).hostname)
    require(profile["publicBase"] == "https://" + relay + BASE)
    page = host(profile["domain"])
    require(len({page, relay, origin_host(profile["commandOrigin"]), origin_host(central)}) == 4)
    require(set(custom) <= {"TMPDIR", "SSL_CERT_FILE", "AD_TO_TEXT_RELAY_PORT"})
    number = port(custom.get("AD_TO_TEXT_RELAY_PORT", DEFAULT_PORT))
    return {"AD_TO_TEXT_RELAY_HOST":relay, "AD_TO_TEXT_PAGE_ORIGINS":"https://" + page,
            "AD_TO_TEXT_RELAY_PORT":str(number)}


def plan(profile, central, custom, command_port):
    settings = visit_settings(profile, central, custom)
    name = settings["AD_TO_TEXT_RELAY_HOST"]
    number = port(settings["AD_TO_TEXT_RELAY_PORT"])
    require(number != port(str(command_port)))
    return {
        "schema":"ats.visitor-edge.v1", "enabled":False, "installed":False,
        "installationId":profile["installationId"],
        "ingress":{"hostname":name, "service":f"http://127.0.0.1:{number}"},
        "accept":{"method":"POST", "path":PATH, "query":False, "tlsRequired":True,
                  "origin":settings["AD_TO_TEXT_PAGE_ORIGINS"], "maxBytes":MAX_BODY},
        "denyOtherRequests":True,
        "limits":{"connections":MAX_CONNECTIONS, "readSeconds":READ_SECONDS,
                  "upstreamTimeoutSeconds":UPSTREAM_SECONDS, "windowSeconds":WINDOW_SECONDS,
                  "perAddress":PER_ADDRESS, "perInstallation":PER_INSTALLATION},
    }


def generate(config, destination, command_port):
    from provision import read, roster, save
    profiles = roster(read(config["rosterFile"]))
    selected, = [row for row in profiles if row["installationId"] == config["installationId"]]
    registration = config["registration"]
    require(registration["kind"] == "self" and registration["host"] == origin_host(selected["commandOrigin"]))
    require(all(registration[k] == selected[k] for k in ("installationId","companyId","tenantId","ownerSubject")))
    settings = config["settings"]
    custom = read(settings["visits"]) if "visits" in settings else {}
    output = plan(selected, config["centralOrigin"], custom, command_port)
    ingress = output["ingress"]
    private(destination.parent, True)
    require(destination.name not in ("", ".", ".."))
    destination.mkdir(mode=0o700, exist_ok=False)
    private(destination, True)
    # Compatible with the literal two-line entries checked in owner_routes.
    # The relay itself enforces the request path before any service call.
    with (destination/"ingress.yaml.disabled").open("x", encoding="ascii") as stream:
        stream.write(f'  - hostname: {ingress["hostname"]}\n    service: {ingress["service"]}\n')
    save(destination/"visitor-edge.json", output)


if __name__ == "__main__":
    from provision import read
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--command-port", required=True, type=int)
    args = parser.parse_args()
    try:
        generate(read(args.input), args.destination, args.command_port)
        print("Disabled visitor ingress prepared. No service or DNS changed.")
    except Exception as exc:
        sys.exit("Visitor edge preparation stopped. " + type(exc).__name__)
