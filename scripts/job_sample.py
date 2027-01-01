"""Count which skills employers name for each role, from their own public hiring systems.

Reads the open postings of a fixed list of employers. It sends no personal data and stores only
titles, addresses, dates and counts, never the text of a posting.
"""

from __future__ import annotations

import html
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

OUT = Path(__file__).parents[1] / "evidence/job-sample.json"
GREENHOUSE = [
    "66degrees", "6sense", "canonical", "cloudflare", "contactmonkey", "coreweave",
    "databricks", "dscout", "elastic", "flohealth", "future", "gitlab", "inmobi", "later",
    "lynxanalytics", "mongodb", "netskope", "particle41llc", "rackner", "redcellpartners",
    "sambanovasystems", "saigroup", "scaleai", "sigmoid", "thenewyorktimes", "togetherai",
    "waymo",
]  # fmt: skip
LEVER = ["egen", "jobgether", "meesho"]
ROLES = {
    "AI Engineer": r"^(senior |sr\.? |staff |lead )?(ai|artificial intelligence) engineer",
    "Applied AI Engineer": r"applied ai engineer",
    "Generative AI Engineer": r"(generative ai|gen ?ai)\b.*engineer|engineer.*(generative ai|gen ?ai)",
    "Machine Learning Engineer": r"machine learning engineer|\bml engineer",
    "Deep Learning Engineer": r"deep learning",
    "LLM Engineer": r"\bllm(ops)?\b",
    "AI Agent Engineer": r"\bagent(s|ic)?\b.*engineer|engineer.*\bagent(s|ic)?\b",
    "MLOps Engineer": r"ml ?ops",
    "Python Developer": r"python",
    "Software Engineer": r"^software engineer",
    "Software Developer": r"^(senior )?software developer",
    "Software Development Engineer": r"software development engineer|\bsde\b",
    "Backend Developer": r"back ?-?end",
    "Full Stack Developer": r"full ?-?stack",
    "Cloud Engineer": r"cloud (infrastructure |platform |support )?engineer",
    "DevOps Engineer": r"dev ?ops|site reliability",
}
SKILLS = {
    "Python": r"\bpython\b", "PyTorch": r"pytorch", "LLMs": r"\bllms?\b|large language model",
    "retrieval (RAG)": r"\brag\b|retrieval", "agents": r"\bagent(s|ic)\b",
    "fine-tuning": r"fine-? ?tun|\blora\b", "evaluation": r"\bevaluat|\bevals?\b",
    "monitoring": r"monitor|observability", "MLflow": r"mlflow",
    "SQL or PostgreSQL": r"\bsql\b|postgres", "FastAPI": r"fastapi", "REST or APIs": r"\bapis?\b",
    "React or TypeScript": r"\breact\b|typescript", "Docker": r"docker|container",
    "Kubernetes": r"kubernetes|\bk8s\b", "AWS, Azure or GCP": r"\baws\b|azure|\bgcp\b|google cloud",
    "Terraform": r"terraform", "CI/CD": r"\bci ?/ ?cd\b|continuous integration",
    "distributed systems": r"distributed (systems?|training|computing)", "Java": r"\bjava\b",
    "GPU or CUDA": r"\bgpus?\b|cuda",
}  # fmt: skip
SENIOR = re.compile(r"senior|\bsr\b|staff|principal|lead|manager|director|distinguished", re.I)


def fetch(source: tuple[str, str]) -> list[dict[str, Any]]:
    kind, board = source
    url = (f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
           if kind == "greenhouse" else f"https://api.lever.co/v0/postings/{board}?mode=json")  # fmt: skip
    request = urllib.request.Request(url, headers={"User-Agent": "job-sample/1.0"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=60) as reply:  # noqa: S310
        body = json.load(reply)
    if kind == "greenhouse":
        return [{"employer": board, "title": j["title"].strip(), "location": j["location"]["name"],
                 "date": j["updated_at"][:10], "url": j["absolute_url"],
                 "text": html.unescape(j.get("content") or "")} for j in body["jobs"]]  # fmt: skip
    return [{"employer": board, "title": j["text"].strip(),
             "location": j["categories"].get("location", ""),
             "date": f"{datetime.fromtimestamp(j['createdAt'] / 1000, UTC):%Y-%m-%d}",
             "url": j["hostedUrl"],
             "text": j.get("descriptionPlain", "") + json.dumps(j.get("lists", []))}
            for j in body]  # fmt: skip


def main() -> None:
    sources = [*(("greenhouse", b) for b in GREENHOUSE), *(("lever", b) for b in LEVER)]
    with ThreadPoolExecutor(4) as pool:
        jobs = [job for found in pool.map(fetch, sources) for job in found]
    roles: dict[str, dict[str, Any]] = {}
    for role, pattern in ROLES.items():
        matches = [j for j in jobs if re.search(pattern, j["title"], re.I)
                   and not re.search(r"manager|director", j["title"], re.I)]  # fmt: skip
        counts = {s: sum(bool(re.search(p, j["text"], re.I)) for j in matches)
                  for s, p in SKILLS.items()}  # fmt: skip
        examples: dict[str, dict[str, Any]] = {}
        for job in sorted(matches, key=lambda j: (bool(SENIOR.search(j["title"])),
                                                  "India" not in j["location"], j["url"])):  # fmt: skip
            examples.setdefault(job["employer"], {k: v for k, v in job.items() if k != "text"})
        roles[role] = {
            "postings": len(matches), "employers": len({j["employer"] for j in matches}),
            "senior": sum(bool(SENIOR.search(j["title"])) for j in matches),
            "skills": dict(sorted(((s, n) for s, n in counts.items() if n), key=lambda i: -i[1])),
            "examples": list(examples.values())[:4],
        }  # fmt: skip
    OUT.write_text(json.dumps({
        "collected": f"{datetime.now(UTC):%Y-%m-%d}", "employers": len(sources),
        "open_postings": len(jobs), "roles": roles,
    }, indent=1, ensure_ascii=False) + "\n")  # fmt: skip
    for role, found in roles.items():
        top = ", ".join(f"{s} {n}" for s, n in list(found["skills"].items())[:9])
        print(
            f"{role}: {found['postings']} ({found['senior']} senior, {found['employers']} empl.): {top}"
        )
        print(
            "   ",
            " || ".join(
                f"{e['employer']}: {e['title']} [{e['location']}]" for e in found["examples"]
            ),
        )


if __name__ == "__main__":
    main()
