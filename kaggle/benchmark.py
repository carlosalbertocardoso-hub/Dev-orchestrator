"""Bounded ML compute benchmark; no credentials or network access."""
import json
import os
import platform
import time
from pathlib import Path

import numpy as np
import torch
from sklearn.datasets import load_digits
from sklearn.model_selection import train_test_split

def benchmark():
    torch.manual_seed(42)
    np.random.seed(42)
    gpu = torch.cuda.is_available()
    device = torch.device("cuda" if gpu else "cpu")
    report = {
        "schema": 1, "python": platform.python_version(),
        "cpu_logical": os.cpu_count(), "torch": str(torch.__version__),
        "gpu_count": torch.cuda.device_count(), "device": str(device),
        "ram_bytes": os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"),
        "gpu": [{"name": torch.cuda.get_device_name(i),
                 "memory_bytes": torch.cuda.get_device_properties(i).total_memory}
                for i in range(torch.cuda.device_count())],
    }
    def sync():
        if gpu:
            torch.cuda.synchronize()
    n = 1024
    a = torch.rand(n, n, device=device)
    b = torch.rand(n, n, device=device)
    for _ in range(3):
        a @ b
    sync()
    start = time.perf_counter()
    for _ in range(20):
        a @ b
    sync()
    seconds = time.perf_counter() - start
    report["matmul"] = {"size": n, "iterations": 20, "seconds": seconds,
                        "approx_gflops": 20 * 2 * n**3 / seconds / 1e9}
    digits = load_digits()
    x_train, x_test, y_train, y_test = train_test_split(
        digits.data / 16.0, digits.target, test_size=0.25,
        random_state=42, stratify=digits.target)
    x = torch.tensor(x_train, dtype=torch.float32, device=device)
    y = torch.tensor(y_train, dtype=torch.long, device=device)
    xt = torch.tensor(x_test, dtype=torch.float32, device=device)
    yt = torch.tensor(y_test, dtype=torch.long, device=device)
    model = torch.nn.Sequential(torch.nn.Linear(64, 128), torch.nn.ReLU(),
                                torch.nn.Linear(128, 10)).to(device)
    opt = torch.optim.Adam(model.parameters(), lr=0.01)
    sync()
    start = time.perf_counter()
    for _ in range(40):
        opt.zero_grad()
        loss = torch.nn.functional.cross_entropy(model(x), y)
        loss.backward()
        opt.step()
    sync()
    elapsed = time.perf_counter() - start
    with torch.no_grad():
        accuracy = (model(xt).argmax(dim=1) == yt).float().mean().item()
    report["ml_digits"] = {"accuracy": accuracy, "seconds": elapsed, "epochs": 40}
    return report

if __name__ == "__main__":
    report = benchmark()
    out = Path("/kaggle/working") if Path("/kaggle/working").is_dir() else Path(".")
    (out / "benchmark.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
