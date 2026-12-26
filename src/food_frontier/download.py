"""Fetch the current Open Food Facts snapshot with revision-aware caching."""

import json
from pathlib import Path

REPO = "openfoodfacts/product-database"
SOURCE = f"https://huggingface.co/datasets/{REPO}"


def download(directory: Path) -> None:
    from huggingface_hub import HfApi, hf_hub_download

    directory.mkdir(exist_ok=True, parents=True)
    info = HfApi().dataset_info(REPO, files_metadata=True)
    size = next(item.size for item in info.siblings if item.rfilename == "food.parquet")
    print(f"Fetching food.parquet ({size / 1e9:.2f} GB) at {info.sha}", flush=True)
    path = Path(
        hf_hub_download(
            REPO, "food.parquet", repo_type="dataset", revision=info.sha, local_dir=directory
        )
    )
    if path.stat().st_size != size:
        raise ValueError("Incomplete download. Run download again.")
    metadata = {
        "source": SOURCE,
        "revision": info.sha,
        "snapshot": info.last_modified.isoformat(),
        "bytes": size,
    }
    (directory / "snapshot.json").write_text(json.dumps(metadata, indent=2))
    print(f"Cached {path}")
