"""Identity and evidence of the exact QA release candidate (pre-merge CI to Deploy QA).

Modes:
  record <dir> <tree> <head> <base>       write <dir>/candidate.json from images/*.tar and frontend.tgz
  verify-archives <dir>                   archives and frontend still match candidate.json
  verify-run <dir> <jobs.json> <attempt> <tree> <head>
                                          candidate.json names this tree/head and the four required
                                          jobs succeeded in exactly that workflow attempt
  accounts <env-file>                     disposable Keycloak accounts in the ephemeral stack only
  token <env-file> [service]              print a fresh ORGANIZATION token for k6 (Analytics by default)
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import sys
import tarfile
import urllib.parse
import urllib.request

SERVICES = ("identity-service", "reports-service", "search-service", "analytics-service")
EXTENDED = {"scraper-service", "enrichment-service", "deduplication-service", "map-service", "organization-service"}
REQUIRED_JOBS = ("Unit Tests", "Functional Tests", "Load Tests", "End-to-End Tests")
# The nine-service candidate also needs these, in the same attempt (HM-58). A step that is skipped is not evidence.
EXTENDED_JOBS = tuple(f"New service tests ({category}, {service})" for service in sorted(EXTENDED) for category in ("unit", "functional"))
EXTENDED_STEPS = {"Load Tests": "Load the Search, Map and Organization APIs and the post pipeline",
                  "End-to-End Tests": "Direct, external and organization publication on the nine services"}
SHA = re.compile(r"[0-9a-f]{40}")


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def image_id(archive):
    """Config digest of a `docker save` archive (legacy and OCI layouts) = the image ID."""
    with tarfile.open(archive) as tar:
        if "manifest.json" in tar.getnames():
            manifest = json.load(tar.extractfile("manifest.json"))
            if len(manifest) != 1:
                raise ValueError(f"{archive.name} must contain exactly one image")
            config = manifest[0]["Config"]
        else:
            def blob(descriptor):
                digest = descriptor["digest"]
                if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                    raise ValueError(f"{archive.name} has an invalid OCI descriptor digest")
                name = "blobs/sha256/" + digest.split(":", 1)[1]
                member = tar.getmember(name)
                if not member.isfile() or member.size != descriptor["size"]:
                    raise ValueError(f"{archive.name} has an invalid OCI blob")
                with tar.extractfile(member) as stream:
                    data = stream.read()
                if hashlib.sha256(data).hexdigest() != digest.split(":", 1)[1]:
                    raise ValueError(f"{archive.name} OCI blob does not match its digest")
                return data

            index = json.load(tar.extractfile("index.json"))
            if len(index["manifests"]) != 1:
                raise ValueError(f"{archive.name} must contain exactly one image")
            manifest = json.loads(blob(index["manifests"][0]))
            configuration = blob(manifest["config"])
            return "sha256:" + hashlib.sha256(configuration).hexdigest()
        match = re.search(r"([0-9a-f]{64})(\.json)?$", config)
        if not match:
            raise ValueError(f"{archive.name} has no content-addressed config")
        member = tar.getmember(config)
        if not member.isfile():
            raise ValueError(f"{archive.name} image config must be a regular file")
        with tar.extractfile(member) as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != match.group(1):
            raise ValueError(f"{archive.name} image config does not match its digest")
    return "sha256:" + actual


def record(directory, tree, head, base):
    if not all(SHA.fullmatch(value) for value in (tree, head, base)):
        raise ValueError("tree, head and base must be full SHA-1 identifiers")
    images = {}
    for service in (*SERVICES, *sorted(EXTENDED)):
        archive = directory / "images" / f"{service}.tar"
        if not archive.exists():
            continue
        images[service] = {"image_id": image_id(archive), "archive_sha256": digest(archive)}
    if "identity-service" not in images:
        raise ValueError("The candidate must include Identity")
    if {p.stem for p in (directory / "images").glob("*.tar")} != set(images):
        raise ValueError("Unexpected image archive in candidate")
    fingerprints = directory / "build-inputs.json"
    if set(images) & EXTENDED and not fingerprints.is_file():
        raise ValueError("Extended candidate requires verified image fingerprints")
    if fingerprints.exists():
        inputs = json.loads(fingerprints.read_text(encoding="utf-8"))
        if set(inputs) != set(images) or any(not re.fullmatch("[a-f0-9]{64}", key) for key in inputs.values()):
            raise ValueError("Missing or invalid image input fingerprints")
        for service, key in inputs.items():
            images[service]["build_inputs_sha256"] = key
    candidate = {"schema": 1, "tree": tree, "head_sha": head, "base_sha": base, "images": images,
                 "frontend": None}
    if (directory / "frontend.tgz").exists():
        candidate["frontend"] = {"sha256": digest(directory / "frontend.tgz")}
    (directory / "candidate.json").write_text(json.dumps(candidate, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return candidate


def verify_archives(directory):
    candidate = json.loads((directory / "candidate.json").read_text(encoding="utf-8"))
    images = set(candidate["images"])
    if "identity-service" not in images or not images <= set(SERVICES) | EXTENDED:
        raise ValueError("Candidate requires Identity and can include only recognized services")
    if set(p.stem for p in (directory / "images").glob("*.tar")) != images:
        raise ValueError("Candidate archive scope differs from its manifest")
    for service, entry in candidate["images"].items():
        archive = directory / "images" / f"{service}.tar"
        if service in EXTENDED and not re.fullmatch(r"[0-9a-f]{64}", entry.get("build_inputs_sha256", "")):
            raise ValueError(f"Missing input provenance for {service}")
        if digest(archive) != entry["archive_sha256"] or image_id(archive) != entry["image_id"]:
            raise ValueError(f"{service} archive does not match candidate.json")
    web = directory / "frontend.tgz"
    if web.exists() != (candidate["frontend"] is not None) or (
            web.exists() and digest(web) != candidate["frontend"]["sha256"]):
        raise ValueError("frontend archive does not match candidate.json")
    return candidate


def verify_run(directory, pages, attempt, tree, head):
    candidate = verify_archives(directory)
    extended = set(candidate["images"]) & EXTENDED
    if extended and set(candidate["images"]) != {*SERVICES, *EXTENDED}:
        raise ValueError("A candidate with new services must hold the nine services")
    if candidate["tree"] != tree or candidate["head_sha"] != head:
        raise ValueError("Candidate evidence was produced for a different tree or pull request head")
    jobs = [job for page in pages for job in page["jobs"]]
    for name in (*REQUIRED_JOBS, *(EXTENDED_JOBS if extended else ())):
        matches = [job for job in jobs if job["name"] == name]
        if len(matches) != 1 or any(job["status"] != "completed" or job["conclusion"] != "success"
                                    or str(job["run_attempt"]) != str(attempt) for job in matches):
            raise ValueError(f"Missing or unsuccessful pre-merge job in this attempt: {name}")
        step = EXTENDED_STEPS.get(name) if extended else None
        if step and [item["conclusion"] for item in matches[0].get("steps", []) if item["name"] == step] != ["success"]:
            raise ValueError(f"{name} did not exercise the new services: {step}")
    return candidate


def accounts(env_file):
    origin = os.environ["CANDIDATE_ORIGIN"]
    context = ssl.create_default_context(cafile=os.environ["CANDIDATE_CA"])
    if not origin.startswith("https://localhost:"):
        raise ValueError("Disposable accounts are created only in the local candidate stack")

    def call(method, path, body=None, token=None, form=False):
        data = urllib.parse.urlencode(body).encode() if form else (json.dumps(body).encode() if body is not None else None)
        headers = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(origin + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(request, context=context, timeout=30) as response:
            raw = response.read()
            return json.loads(raw) if raw else None

    token = call("POST", "/auth/realms/master/protocol/openid-connect/token",
                 {"grant_type": "password", "client_id": "admin-cli", "username": "candidate-admin",
                  "password": os.environ["ADMIN_PASSWORD"]}, form=True)["access_token"]
    realm = "/auth/admin/realms/huellamap"
    web = call("GET", f"{realm}/clients?clientId=huellamap-web", token=token)[0]
    web["redirectUris"] = sorted(set(web.get("redirectUris", [])) | {f"{origin}/oidc/callback"})
    web["webOrigins"] = sorted(set(web.get("webOrigins", [])) | {origin})
    # The web returns to its home page, which is not a sign-in address: "+" would refuse it.
    logout = web.setdefault("attributes", {}).get("post.logout.redirect.uris", "")
    web["attributes"]["post.logout.redirect.uris"] = "##".join(filter(None, [logout, f"{origin}/"]))
    call("PUT", f"{realm}/clients/{web['id']}", web, token=token)
    analytics = os.environ.get("CANDIDATE_ANALYTICS_ENABLED", "true") == "true"
    client_secret = os.environ.get("CANDIDATE_ORGANIZATION_SECRET")  # Only with the new services.
    if analytics:
        # Load-test token client: disposable, direct grants, only in this stack.
        call("POST", f"{realm}/clients", {"clientId": "candidate-load", "publicClient": True, "directAccessGrantsEnabled": True,
                                          "standardFlowEnabled": False,
                                          # basic carries the UUID subject and roles the realm roles Analytics requires.
                                          "defaultClientScopes": ["basic", "roles"],
                                          "optionalClientScopes": [f"{name}-service-audience" for name in (
                                              "analytics", "search", *(("reports", "organization", "enrichment", "deduplication")
                                                                       if client_secret else ()))]},
             token=token)
    env = {"E2E_API_BASE_URL": origin, "IDENTITY_ISSUER": f"{origin}/auth/realms/huellamap",
           "SSL_CERT_FILE": os.environ["CANDIDATE_CA"], "CANDIDATE_ORIGIN": origin}
    if client_secret:
        # The identity of Organization Management. In QA the realm task does the same with the secret of SSM.
        client = call("GET", f"{realm}/clients?clientId=organization-service", token=token)[0]
        call("PUT", f"{realm}/clients/{client['id']}", {**client, "enabled": True, "secret": client_secret}, token=token)
        service = call("GET", f"{realm}/clients/{client['id']}/service-account-user", token=token)
        call("POST", f"{realm}/users/{service['id']}/role-mappings/realm",
             [call("GET", f"{realm}/roles/ORGANIZATION_SERVICE", token=token)], token=token)
    roles = {"ORG": "ORGANIZATION", "ORG_B": "ORGANIZATION", "ADMIN": "ADMIN"}
    labels = ("USER_A", "USER_B", *(("ORG",) if analytics else ()), *(("ORG_B", "ADMIN") if client_secret else ()))
    for label in labels:
        username = f"candidate-{label.lower().replace('_', '-')}-{secrets.token_hex(4)}"
        password = "Hm37!" + secrets.token_urlsafe(24)
        call("POST", f"{realm}/users", {"username": username, "email": f"{username}@candidate.invalid",
                                        "firstName": "Candidate", "lastName": label, "enabled": True,
                                        "emailVerified": True, "requiredActions": [],
                                        "credentials": [{"type": "password", "value": password, "temporary": False}]},
             token=token)
        user = call("GET", f"{realm}/users?exact=true&username={username}", token=token)[0]
        if label in roles:
            call("POST", f"{realm}/users/{user['id']}/role-mappings/realm",
                 [call("GET", f"{realm}/roles/{roles[label]}", token=token)], token=token)
        env[f"QA_E2E_{label}_USERNAME"], env[f"QA_E2E_{label}_PASSWORD"] = username, password
    Path(env_file).write_text("".join(f"{key}={value}\n" for key, value in env.items()), encoding="utf-8")
    os.chmod(env_file, 0o600)
    print(f"disposable candidate accounts: {', '.join(labels)}")


def token(env_file, service="analytics"):
    env = dict(line.rstrip("\n").partition("=")[::2] for line in Path(env_file).read_text(encoding="utf-8").splitlines())
    origin = env["CANDIDATE_ORIGIN"]
    if not origin.startswith("https://localhost:"):
        raise ValueError("Tokens are issued only by the local candidate stack")
    body = urllib.parse.urlencode({"grant_type": "password", "client_id": "candidate-load",
                                   "scope": f"openid {service}-service-audience",
                                   "username": env["QA_E2E_ORG_USERNAME"], "password": env["QA_E2E_ORG_PASSWORD"]}).encode()
    request = urllib.request.Request(f"{origin}/auth/realms/huellamap/protocol/openid-connect/token", data=body,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
    context = ssl.create_default_context(cafile=env["SSL_CERT_FILE"])
    with urllib.request.urlopen(request, context=context, timeout=30) as response:
        sys.stdout.write(json.load(response)["access_token"])


def main():
    mode, *args = sys.argv[1:] or [""]
    try:
        if mode == "record" and len(args) == 4:
            record(Path(args[0]), *args[1:])
        elif mode == "verify-archives" and len(args) == 1:
            verify_archives(Path(args[0]))
        elif mode == "verify-run" and len(args) == 5:
            pages = json.loads(Path(args[1]).read_text(encoding="utf-8"))
            verify_run(Path(args[0]), pages, args[2], args[3], args[4])
        elif mode == "accounts" and len(args) == 1:
            accounts(args[0])
        elif mode == "token" and len(args) in (1, 2):
            token(*args)
        else:
            raise SystemExit(__doc__)
    except (OSError, KeyError, ValueError, TypeError, tarfile.TarError) as error:
        raise SystemExit(f"Candidate evidence rejected: {error}") from error
    if mode not in ("accounts", "token"):
        print(f"candidate evidence {mode}: ok")


if __name__ == "__main__":
    main()
