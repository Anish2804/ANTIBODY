# Role evidence

What employers ask for, what this repository shows, and what it does not. Sample of 2026-12-31:
5,474 open postings of 30 employers, read from their own public hiring systems
([counts and links](../evidence/job-sample.json), `scripts/job_sample.py`).

**Read the numbers with care.** The employers were chosen for having an open, readable job board, so this is
not a market survey. A count is the number of postings that contain the word anywhere, including the
company's description of itself. About half carry a senior title. Titles overlap, and one posting can count for
two roles.

## Matrix

| Role | Postings (senior) | Named most often | Shown here | Where | Not shown |
|---|---|---|---|---|---|
| R01 AI Engineer | 15 (5) | retrieval (RAG) 15, agents 14, LLMs 12, evaluation 12, fine-tuning 10 | Diagnosis by substitution decides whether training is involved before anything is trained | [case studies](case-studies.md), `tests/test_assistant.py` | No real users |
| R02 Applied AI Engineer | 7 (4) | agents 7, evaluation 6, retrieval (RAG) 4, monitoring 4, Python 3 | Two-person review, a hidden evaluation and a release gate that refused every learned repair | [confirmation](../evidence/confirmation.json), [gate](../configs/release.yaml) | No business figures |
| R03 Generative AI Engineer | 7 (5) | LLMs 7, agents 6, evaluation 5, Kubernetes 5, monitoring 4 | Grounded answers with citations, prompt and retrieval variants, LoRA retraining | [ANTIBODY.md](ANTIBODY.md), [experiment](../evidence/experiment.json) | No foundation-model training |
| R04 Machine Learning Engineer | 47 (30) | evaluation 40, Python 35, PyTorch 34, fine-tuning 23, LLMs 21 | Splits by entity group, ranked retrieval against three baselines, grouped bootstrap, power analysis | [dataset card](dataset-card.md), [power](../evidence/power.json) | Generated labels only |
| R05 Deep Learning Engineer | 0 (0) | no matching title; see Machine Learning Engineer | PyTorch per-record LoRA gradients checked against finite differences; KL-anchored update | `tests/test_ml.py`, [profile](../evidence/attribution-profile.json) | GPU training only in studies on one Tesla T4 each, none distributed |
| R06 LLM Engineer | 5 (4) | Python 5, LLMs 5, evaluation 5, PyTorch 3, agents 3 | Tokenizer, masking, greedy JSON generation, adapter swaps on one resident base model | `tests/test_runtime.py`, [startup](../evidence/startup.json) | 135M model on a CPU; 8-bit weights only in the [browser](../evidence/browser-model.json) |
| R07 AI Agent Engineer | 53 (41) | agents 50, Python 34, evaluation 29, LLMs 28, REST or APIs 27 | One typed tool with recorded steps and replay without side effects. The steps from diagnosis to rollback are jobs that continue after a crash, and a second person approves each change | [architecture](architecture.md), `tests/test_assistant.py`, `tests/test_store.py`, [release drive](../evidence/release-drive.json) | No planning agent: the order of steps is fixed, and only a person approves, releases or edits data |
| R08 Junior MLOps Engineer | 5 (3) | MLflow 5, Kubernetes 5, AWS, Azure or GCP 5, Python 4, LLMs 4 | MLflow tracking, dataset revisions, resumable training, evidence checksums in CI | `tests/test_tracking.py`, [CI](../.github/workflows/ci.yml) | No managed service, no Kubernetes |
| R09 Associate MLOps Engineer | 5 (3) | MLflow 5, Kubernetes 5, AWS, Azure or GCP 5, Python 4, LLMs 4 | Shadow, canary, automatic rollback, traffic-shift monitor | [release drive](../evidence/release-drive.json), [drift study](../evidence/drift-study.json) | No field traffic |
| R10 Python Developer | 23 (9) | Python 23, Kubernetes 15, monitoring 11, Docker 11, AWS, Azure or GCP 10 | Strictly typed service, batched scoring, profiling | [reference](reference.md), [profile](../evidence/attribution-profile.json) | No native extension |
| R11 Software Engineer | 116 (0) | Python 54, Kubernetes 50, distributed systems 49, monitoring 41, REST or APIs 40 | Lifecycle state machines, leases with epochs, transactional jobs | `tests/test_store.py`, `tests/test_api.py` | One machine |
| R12 Software Developer | 8 (5) | monitoring 6, SQL or PostgreSQL 6, REST or APIs 6, CI/CD 6, Java 4 | Two task families behind one contract; extension tutorial | [extending](extending.md) | Few integrations |
| R13 Software Development Engineer | 6 (1) | Python 5, monitoring 5, Kubernetes 4, Terraform 4, REST or APIs 3 | Fair queue, idempotent commands, measured overload | [load](../evidence/load.json), [soak](../evidence/soak.json) | Multi-host capacity not measured |
| R14 Backend Developer | 69 (43) | agents 43, Docker 38, REST or APIs 34, monitoring 31, Kubernetes 30 | FastAPI, PostgreSQL, server-sent events, tenant isolation, per-user limits | [reference](reference.md), [load](../evidence/load.json) | Single region |
| R15 Full Stack Developer | 61 (38) | REST or APIs 45, React or TypeScript 42, AWS, Azure or GCP 32, evaluation 30, SQL or PostgreSQL 30 | React and TypeScript console and static site, tested in three browsers with an accessibility checker | `web/tests`, [rendering](../evidence/rendering.json) | No screen reader session; visitors can send their page speed, and [none has yet](../evidence/field-speed.json) |
| R16 Cloud Engineer | 12 (5) | monitoring 9, Docker 9, Kubernetes 9, AWS, Azure or GCP 9, Terraform 9 | Containers pinned by digest, static hosting, restore drill, encrypted backups in S3-compatible object storage (52 MB each, 1.5 GiB for 30 days) | [compose file](../infra/compose.yaml), [object storage](../evidence/offsite.json), [restore](../evidence/restore-drill.json), [point in time](../evidence/point-in-time.json) | The store ran locally: no cloud account, Terraform or Kubernetes. Several hosts would need shared model files and a load balancer; neither was tried |
| R17 DevOps Engineer | 55 (30) | monitoring 50, Docker 48, Python 45, Kubernetes 45, Terraform 41 | CI, hashed migrations, image and dependency scans, alerts, recovery drills | [operations](operations.md), [image scan](../evidence/image-scan.json), [build times](../evidence/ci-times.json): CI 176 s in the median | No cluster |

## Repeated signals and gaps

- **Evaluation is asked for in most AI roles**, which is the part this project covers in most depth.
- **Kubernetes, a cloud provider and Terraform** lead the operations roles. None is used here, because the
  budget is zero and one laptop does not need a cluster. This is the largest gap.
- **Agents** are named in nearly all applied AI postings. This assistant is a fixed pipeline with one tool.
- **Python and PyTorch** are common in machine learning roles and are used throughout.
- **Conflict:** the same title covers different work. An "AI Engineer" can be a customer-facing deployment
  role or a model role, so read the posting, not the title.
- **Missing coverage:** no posting in the sample is titled deep learning engineer, junior MLOps or associate MLOps.

## Postings per role

The date is the employer's last update, or the creation date where the system gives no other. Links stop
working when a position closes.

**AI Engineer**

- [AI Engineer (India)](https://job-boards.greenhouse.io/lynxanalytics/jobs/8647303002), lynxanalytics, Pune, Maharashtra, India, level not in title, 2026-07-23
- [AI Engineer](https://job-boards.greenhouse.io/particle41llc/jobs/4973733008), particle41llc, India - Remote, level not in title, 2025-12-28
- [AI Engineer – Forward Deployed Engineering (AI FDE)](https://databricks.com/company/careers/open-positions/job?gh_jid=8410762002), databricks, United States, level not in title, 2026-12-22
- [AI Engineer](https://job-boards.greenhouse.io/inmobi/jobs/8113314), inmobi, San Mateo, CA, level not in title, 2026-12-23

**Applied AI Engineer**

- [Applied AI Engineer](https://databricks.com/company/careers/open-positions/job?gh_jid=8091041002), databricks, Belgrade, Serbia, level not in title, 2026-12-04
- [Applied AI Engineer](https://job-boards.greenhouse.io/future/jobs/4745515005), future, Remote, level not in title, 2026-10-20
- [Applied AI Engineer](https://job-boards.greenhouse.io/scaleai/jobs/4751059005), scaleai, Kuwait City, Kuwait, level not in title, 2026-11-18
- [Senior Applied AI Engineer, Enterprise AI](https://job-boards.greenhouse.io/gitlab/jobs/8556658002), gitlab, Remote, United States, senior, 2026-12-22

**Generative AI Engineer**

- [AI/ML Engineer — Generative AI Mission Systems](https://job-boards.greenhouse.io/rackner/jobs/4717776005), rackner, Remote, level not in title, 2026-11-24
- [Infrastructure Software Engineer, Enterprise GenAI](https://job-boards.greenhouse.io/scaleai/jobs/4665557005), scaleai, San Francisco, CA; New York, NY, level not in title, 2026-12-19
- [Staff Software Engineer - GenAI inference](https://databricks.com/company/careers/open-positions/job?gh_jid=8202698002), databricks, San Francisco, California, senior, 2026-12-04
- [Senior Engineer, Developer Platforms and Generative AI](https://job-boards.greenhouse.io/thenewyorktimes/jobs/4696589005), thenewyorktimes, New York, NY, senior, 2026-12-23

**Machine Learning Engineer**

- [Machine Learning Engineer, Simulation Realism](https://careers.withwaymo.com/jobs?gh_jid=6499165), waymo, Mountain View, CA, USA, level not in title, 2026-12-07
- [SDE IV (ML Engineering)](https://job-boards.greenhouse.io/inmobi/jobs/8073655), inmobi, Lucknow, level not in title, 2026-12-23
- [AI/ML Engineer — Generative AI Mission Systems](https://job-boards.greenhouse.io/rackner/jobs/4717776005), rackner, Remote, level not in title, 2026-11-24
- [Machine Learning Engineer, Public Sector](https://job-boards.greenhouse.io/scaleai/jobs/4631848005), scaleai, Denver, CO; Honolulu, HI; Washington, DC, level not in title, 2026-12-18

**LLM Engineer**

- [2027 Summer Intern, PhD, Research, Multimodal LLM](https://careers.withwaymo.com/jobs?gh_jid=8418200), waymo, Mountain View, CA, USA, level not in title, 2026-12-07
- [Lead – MLOps & LLMOps](https://job-boards.greenhouse.io/sigmoid/jobs/8995057002), sigmoid, Bengaluru, Karnataka, India, senior, 2026-12-21
- [Staff Machine Learning Engineer, CustomerLake (ML/LLM)](https://databricks.com/company/careers/open-positions/job?gh_jid=8923831002), databricks, New York City, New York, senior, 2026-12-04
- [Senior LLM Engineer, R&D](https://job-boards.greenhouse.io/thenewyorktimes/jobs/4751497005), thenewyorktimes, New York, NY, senior, 2026-12-23

**AI Agent Engineer**

- [Software Engineer, Agentic Discovery](https://boards.greenhouse.io/cloudflare/jobs/8264687?gh_jid=8264687), cloudflare, In-Office, level not in title, 2026-12-04
- [Backend Engineer, Trusted Agentic Development](https://job-boards.greenhouse.io/gitlab/jobs/8935315002), gitlab, Remote, Poland, level not in title, 2026-12-22
- [Frontier Agents Engineer (Forward Deployed Engineering)](https://job-boards.greenhouse.io/scaleai/jobs/4694861005), scaleai, San Francisco, CA, level not in title, 2026-11-18
- [Software Engineer 3, Search Developer and Agentic Experience](https://www.mongodb.com/careers/job/?gh_jid=8306658), mongodb, Dublin, Ireland, level not in title, 2026-12-23

**MLOps Engineer**

- [DataOps / MLOps Engineer II](https://job-boards.greenhouse.io/sigmoid/jobs/8936127002), sigmoid, Bengaluru, Karnataka, India, level not in title, 2026-12-08
- [MLOps Field Engineer](https://job-boards.greenhouse.io/canonical/jobs/6783943), canonical, Home based - Worldwide, level not in title, 2026-08-05
- [Sr. ML Ops Engineer, Forward-Deployed](https://boards.greenhouse.io/6sense/jobs/8304088?gh_jid=8304088), 6sense, San Francisco, California, United States, senior, 2026-10-30
- [Senior MLOps Engineer](https://job-boards.greenhouse.io/later/jobs/8552308002), later, Boston, Massachusetts, United States; Vancouver, British Columbia, Canada, senior, 2026-12-18

**Python Developer**

- [Software Engineer (Python/Linux/Packaging)](https://job-boards.greenhouse.io/canonical/jobs/2413329), canonical, Home Based - Americas, level not in title, 2026-08-05
- [Intermediate Backend Engineer (Python), AI Platform: Evaluations](https://job-boards.greenhouse.io/gitlab/jobs/8973357002), gitlab, Remote, Canada; Remote, United States, level not in title, 2026-12-22
- [Engenheiro de Dados Sênior – Python e Integrações](https://jobs.lever.co/jobgether/f35cce32-f648-4dac-b17b-be85b000ab16), jobgether, Brazil, level not in title, 2026-12-29
- [Principal Application Architect – (Python/Java)](https://jobs.lever.co/egen/71d944b2-95a7-4762-a524-02398c718884), egen, Hyderabad, senior, 2026-11-23

**Software Engineer**

- [Software Engineer, Delivery : Release](https://job-boards.greenhouse.io/gitlab/jobs/8916232002), gitlab, Bangalore, India, level not in title, 2026-12-23
- [Software Engineer, Test](https://jobs.lever.co/jobgether/4381b922-6825-49c6-b2a3-879879651167), jobgether, India, level not in title, 2026-12-24
- [Software Engineer, Deploy at Scale](https://boards.greenhouse.io/cloudflare/jobs/7302931?gh_jid=7302931), cloudflare, Hybrid, level not in title, 2026-12-04
- [Software Engineer](https://careers.withwaymo.com/jobs?gh_jid=8407626), waymo, PERM - N/A, level not in title, 2026-12-30

**Software Developer**

- [Software Developer/Software Engineer in Test](https://jobs.lever.co/jobgether/d2790a8f-b4a0-48d6-9dca-5db555fe1d11), jobgether, Indiana, level not in title, 2026-12-31
- [Software Developer in Observability](https://job-boards.greenhouse.io/canonical/jobs/2166631), canonical, Home based - EMEA, level not in title, 2026-11-19
- [Senior Software Developer - Vector Search - Elasticsearch](https://jobs.elastic.co/jobs?gh_jid=8066493&gh_jid=8066493), elastic, Canada, senior, 2026-12-08

**Software Development Engineer**

- [Software Development Engineer II](https://job-boards.greenhouse.io/sigmoid/jobs/4808098002), sigmoid, Bengaluru, Karnataka, India, level not in title, 2026-11-17
- [SDE IV - Engineering](https://job-boards.greenhouse.io/inmobi/jobs/7270099), inmobi, Lucknow, level not in title, 2026-12-23
- [Software Development Engineer III DevOps](https://jobs.lever.co/meesho/60e0d986-abe8-42ee-b172-0d9aecb307b7), meesho, Bangalore, Karnataka, level not in title, 2026-06-08
- [Staff Software Development Engineer in Test, Secure Web Gateway](https://www.netskope.com/company/careers/open-positions/?gh_jid=8072229), netskope, Santa Clara, California, United States, senior, 2026-12-15

**Backend Developer**

- [Salesforce Commerce Cloud (SFCC) Backend Developer](https://jobs.lever.co/jobgether/51ab80b1-ec27-482c-bb3d-16823b118fbc), jobgether, India, level not in title, 2026-12-31
- [Software Engineer - Backend](https://databricks.com/company/careers/open-positions/job?gh_jid=7737233002), databricks, Aarhus, Denmark, level not in title, 2026-12-04
- [Software Developer (Backend SaaS)](https://job-boards.greenhouse.io/canonical/jobs/4647417), canonical, Home Based - Americas, level not in title, 2026-08-05
- [Intermediate Backend Engineer, Pipeline Authoring](https://job-boards.greenhouse.io/gitlab/jobs/8773028002), gitlab, Remote, Poland, level not in title, 2026-12-22

**Full Stack Developer**

- [Fullstack Developer (India)](https://job-boards.greenhouse.io/lynxanalytics/jobs/8520230002), lynxanalytics, Pune, Maharashtra, India, level not in title, 2026-06-08
- [Full Stack Javascript & Database Developer](https://job-boards.greenhouse.io/particle41llc/jobs/4484773008), particle41llc, India - Remote, level not in title, 2025-03-06
- [Forward Deployed Engineer - full Stack](https://databricks.com/company/careers/open-positions/job?gh_jid=8462016002), databricks, Amsterdam, Netherlands, level not in title, 2026-12-21
- [Software Engineer - Fullstack/AI](https://job-boards.greenhouse.io/contactmonkey/jobs/4717437006), contactmonkey, Toronto, level not in title, 2026-12-03

**Cloud Engineer**

- [Cloud Platform Engineer Intern (India)](https://sambanova.ai/sambanova-available-positions/?gh_jid=6271382004), sambanovasystems, Bengaluru, Karnataka, India, level not in title, 2026-12-04
- [Cloud Infrastructure Engineer](https://coreweave.com/careers/job?4734795006&board=coreweave&gh_jid=4734795006), coreweave, Dallas, TX / Bellevue, WA / Sunnyvale, CA, level not in title, 2026-12-10
- [Cloud Support Engineer](https://job-boards.greenhouse.io/canonical/jobs/2456563), canonical, Home based - Worldwide, level not in title, 2026-08-05
- [Cloud Platform Engineer](https://jobs.lever.co/jobgether/9ba3f6ac-a527-49b6-942e-259ed2b33a47), jobgether, Romania, level not in title, 2026-12-24

**DevOps Engineer**

- [DevOps Engineer (GCP)](https://job-boards.greenhouse.io/particle41llc/jobs/4499242008), particle41llc, India - Remote, level not in title, 2025-03-06
- [DevOps Engineer](https://jobs.lever.co/jobgether/82db44f9-11b7-45f3-90a6-8453a6eb8c59), jobgether, India, level not in title, 2026-12-29
- [Site Reliability / Gitops Engineer](https://job-boards.greenhouse.io/canonical/jobs/1747487), canonical, Home based - Worldwide, level not in title, 2026-11-26
- [Intermediate Site Reliability Engineer - Application Security](https://job-boards.greenhouse.io/contactmonkey/jobs/4719230006), contactmonkey, Toronto, level not in title, 2026-12-07
