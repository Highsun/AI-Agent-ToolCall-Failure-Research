import concurrent.futures
import json
import subprocess
import sys
from pathlib import Path

revs = {
    "4": "4dcb3d101c2a062e5c1d4bb173588c54ea6c4d25",
    "8": "545dc4251c05440727734bcd94334791f6ab0192",
}


def fetch(size):
    repo = f"mlx-community/Qwen3-{size}B-4bit"
    base = "https://hf-mirror.com/" + repo + "/resolve/" + revs[size] + "/"
    path = Path(__file__).resolve().parents[2] / "runtime/models" / repo.split("/")[1]
    path.mkdir(exist_ok=True, parents=True)

    weight_bytes = {"4": 2263022529, "8": 4607835174}[size]

    def one(file):
        dest = path / file
        if dest.exists():
            if file.endswith(".safetensors") and dest.stat().st_size != weight_bytes:
                raise ValueError(f"Unexpected local model file size: {dest}")
            return
        tmp = path / (file + ".part")
        subprocess.run(
            [
                "curl",
                "-fsSL",
                "--proto",
                "=https",
                "--retry",
                "4",
                "--connect-timeout",
                "15",
                "--speed-limit",
                "3000",
                "--speed-time",
                "45",
                "-C",
                "-",
                "-o",
                str(tmp),
                base + file,
            ],
            check=True,
        )
        if file.endswith(".json"):
            json.loads(tmp.read_bytes())
        if file.endswith("safetensors") and tmp.stat().st_size != weight_bytes:
            raise ValueError("short download")
        tmp.rename(dest)
        print(dest.name, size, dest.stat().st_size, flush=True)

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(
            pool.map(
                one,
                [
                    "model.safetensors",
                    "config.json",
                    "tokenizer_config.json",
                    "tokenizer.json",
                    "model.safetensors.index.json",
                    "merges.txt",
                    "vocab.json",
                    "special_tokens_map.json",
                    "added_tokens.json",
                ],
            )
        )


for s in sys.argv[1:] or ["4", "8"]:
    fetch(s)
