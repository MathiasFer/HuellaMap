#!/usr/bin/env python3
"""Stage the QA V3 Reports release with only the private broker adapter backport."""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

REVISION = "df6182fed0f79a24bf3be5f9e51b4df7949d7b4f"
SOURCE = Path("services/reports-service")
JAVA = Path("src/main/java/org/huellamap/reports")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new empty staging directory")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("staging directory must be empty")
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / "release.zip"
        subprocess.run(["git", "archive", "-o", str(archive), REVISION, str(SOURCE)],
                       cwd=root, check=True)
        with zipfile.ZipFile(archive) as release:
            release.extractall(out)
    stage = out / SOURCE
    original = root / SOURCE / JAVA
    target = stage / JAVA
    adapter = (original / "infrastructure/BrokerObjectStorage.java").read_text(encoding="utf-8")
    adapter = re.sub(r"(?ms)^    @Override\n    public PublicPhotoAccess signGet\(.*?^    \}\n\n", "", adapter)
    adapter = re.sub(r'(?ms)^        if \(!signingHost\.matches\(.*?^        \}\n', "", adapter)
    adapter = adapter.replace("import org.huellamap.reports.application.PublicPhotoAccess;\n", "")
    adapter = adapter.replace("import org.huellamap.reports.application.port.ObjectStorage;\n", "")
    adapter = adapter.replace("import java.time.Instant;\n", "")
    adapter = adapter.replace("    private final String signingHost;\n", "")
    adapter = adapter.replace("URI endpoint, String signingHost, Path identity", "URI endpoint, Path identity")
    adapter = adapter.replace("        this.signingHost = signingHost;\n", "")
    adapter = re.sub(r"(?m)^    private record SignedObject.*\n", "", adapter)
    if "signGet" in adapter or "signingHost" in adapter or "SignedObject" in adapter:
        raise RuntimeError("Current broker adapter contract changed")
    (target / "infrastructure/BrokerObjectStorage.java").write_text(adapter, encoding="utf-8")
    port = target / "application/port"
    port.mkdir(parents=True, exist_ok=True)
    (port / "StorageUnavailableException.java").write_bytes(
        (original / "application/port/StorageUnavailableException.java").read_bytes())
    config = (original / "config/BrokerStorageConfig.java").read_text(encoding="utf-8")
    config = config.replace("reports.application.port.ObjectStorage", "reports.infrastructure.ObjectStorage")
    config = re.sub(r'(?m)^.*@Value\("\$\{REPORTS_STORAGE_BROKER_SIGNING_HOST\}"\).*\n', "", config)
    config = config.replace("origin, signingHost, identity", "origin, identity")
    (target / "config/BrokerStorageConfig.java").write_text(config, encoding="utf-8")
    for filename, annotation in (("config/StorageConfig.java", "@Configuration"),
                                 ("infrastructure/S3ObjectStorage.java", "@Component")):
        path = target / filename
        text = path.read_text()
        text = text.replace("\nimport ", "\nimport org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;\nimport ", 1)
        text = text.replace(annotation, annotation +
            '\n@ConditionalOnProperty(name = "huellamap.storage.provider", havingValue = "s3", matchIfMissing = true)', 1)
        path.write_text(text, encoding="utf-8")
    handler = target / "api/ApiExceptionHandler.java"
    text = handler.read_text()
    text = text.replace("\nimport ", "\nimport org.huellamap.reports.application.port.StorageUnavailableException;\nimport ", 1)
    text = text.replace('    @ExceptionHandler(IllegalArgumentException.class)', '''    @ExceptionHandler(StorageUnavailableException.class)
    ProblemDetail handleStorageUnavailable(StorageUnavailableException error) {
        return ProblemDetail.forStatusAndDetail(HttpStatus.SERVICE_UNAVAILABLE, error.getMessage());
    }

    @ExceptionHandler(IllegalArgumentException.class)''', 1)
    if "handleStorageUnavailable" not in text:
        raise RuntimeError("Baseline exception mapping changed")
    handler.write_text(text, encoding="utf-8")
    tests = Path("src/test/java/org/huellamap/reports/infrastructure")
    test = (root / SOURCE / tests / "BrokerObjectStorageTest.java").read_text(encoding="utf-8")
    test = test.replace("import org.huellamap.reports.application.port.ObjectStorage;\n", "")
    test = test.replace("import software.amazon.awssdk.services.s3.presigner.S3Presigner;\n", "")
    test = re.sub(r'(?m)^.*"REPORTS_STORAGE_BROKER_SIGNING_HOST=.*\n', "", test)
    test = test.replace(".doesNotHaveBean(S3Presigner.class)", "")
    test = re.sub(r'"isolated[.]s3[.]us-east-1[.]amazonaws[.]com",\s*', "", test)
    test = re.sub(r'(?m)^.*storage.signGet\(.*\n', '', test)
    (stage / tests / "BrokerObjectStorageTest.java").write_text(test, encoding="utf-8")
    migrations = sorted(p.name.split("__")[0] for p in (stage / "src/main/resources/db/migration").glob("*.sql"))
    if migrations != ["V1", "V2", "V3"]:
        raise RuntimeError("Unexpected Flyway versions in staged release")
    print(stage)


if __name__ == "__main__":
    main()
