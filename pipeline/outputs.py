"""Each run's fills and daily equity, kept in object storage for the viewer (decision 0038).

The ledger commits to a run's result by hash (``result_hash`` in its closing payload,
readable in ``run_closes``). The result itself, ``result_payload`` in canonical JSON, is
kept here under ``runs/{workspace}/{run_id}/{result_hash}.json``. A read names the hash it
expects and is refused if the bytes do not hash to it, so a stored result cannot be
altered without the viewer saying so.

Results are strategy content (CLAUDE.md rule 9): they go only to this store, never to a
log, and keys are prefixed by workspace (docs/06). The bucket has no object lock: results
can be deleted when their retention ends, and the ledger's hash still stands.
"""

import json
import re
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError

from pipeline.ledger.canonical import JSONValue, canonical_json, sha256_hex

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

# The same safe alphabet as ledger anchors' keys; run ids are UUIDs.
_KEY_PART = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_HASH = re.compile(r"^[0-9a-f]{64}$")


class OutputStoreError(RuntimeError):
    """A result is missing, or the stored bytes do not match the ledger's hash."""


def output_key(workspace_id: str, run_id: str, result_hash: str) -> str:
    for name, value in (("workspace_id", workspace_id), ("run_id", run_id)):
        if not _KEY_PART.fullmatch(value):
            raise ValueError(f"{name} is not usable in an object key")
    if not _HASH.fullmatch(result_hash):
        raise ValueError("result_hash must be 64 lowercase hex characters")
    return f"runs/{workspace_id}/{run_id}/{result_hash}.json"


class OutputStore:
    """Run results in one S3-compatible bucket."""

    def __init__(self, client: "S3Client", bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    def put(self, workspace_id: str, run_id: str, result: JSONValue) -> str:
        """Store ``result`` in canonical form and return its hash."""
        body = canonical_json(result)
        result_hash = sha256_hex(body)
        self._client.put_object(
            Bucket=self._bucket,
            Key=output_key(workspace_id, run_id, result_hash),
            Body=body,
            ContentType="application/json",
        )
        return result_hash

    def get(self, workspace_id: str, run_id: str, result_hash: str) -> JSONValue:
        """The result the ledger committed to as ``result_hash``."""
        key = output_key(workspace_id, run_id, result_hash)
        try:
            body = self._client.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise OutputStoreError(f"run {run_id}: result not stored") from exc
            raise
        if sha256_hex(body) != result_hash:
            raise OutputStoreError(f"run {run_id}: stored result does not match the ledger")
        value: JSONValue = json.loads(body)
        return value
