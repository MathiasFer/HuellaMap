"""Validate the centralized public and protected API contracts."""
from pathlib import Path

from openapi_spec_validator import validate
from openapi_spec_validator.readers import read_from_filename


def main():
    root = Path(__file__).resolve().parent
    paths = sorted(root.glob("*-service.json")) + sorted(root.glob("*-service.yaml"))
    if not paths:
        raise ValueError("No OpenAPI contracts were selected")
    operations = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
    for path in paths:
        spec, base = read_from_filename(str(path))
        validate(spec, base_uri=base)
        for item in spec["paths"].values():
            for method, operation in item.items():
                if method in operations and "security" not in operation and "security" not in spec:
                    raise ValueError(f"{path.name}: {operation.get('operationId', method)} has no access policy")
        print(f"Valid: {path.name}")


if __name__ == "__main__":
    main()
