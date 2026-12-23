# %%
# Kaggle Benchmarks task: can a cheap model sort a request into the planner's subtask kinds?
# Synthetic cases about this orchestrator only. No personal, client or business data.
import json

import kaggle_benchmarks as kbench

KINDS = {
    "deterministic": "a script or command does it, no language model needed",
    "verification": "run tests or checks in CI",
    "research": "find out facts from documentation or the web",
    "strategy": "decide priorities or trade-offs",
    "implementation": "write or change product code",
    "tests": "write new tests for existing code",
    "review": "independent review of a change",
    "ml_experiment": "train or measure a model on a dataset",
    "llm_evaluation": "compare language models or prompts on test cases",
    "model_discovery": "look for open models or datasets",
    "deploy": "publish an application to a hosting service",
    "hosting_read": "inspect an existing hosting deployment state or build logs without changing it",
    "gsc_read": "read aggregate Google Search Console search performance metrics",
    "ga4_read": "read aggregate Google Analytics 4 sessions or events",
}

CASES = [
    ("Compute the SHA-256 of every manifest and list them.", "deterministic"),
    ("Run the whole unit test suite on the pull request and report the exit code.", "verification"),
    ("Find out from the official changelog whether a command line flag was removed.", "research"),
    ("Choose which of two pending improvements we should do first, and say why.", "strategy"),
    ("Add a command that prints the state of each task to the existing module.", "implementation"),
    ("Write unit tests that cover the error paths of the ledger parser.", "tests"),
    ("Look at this diff as a second pair of eyes before anyone merges it.", "review"),
    ("Train a small classifier on a public dataset and report its accuracy on a GPU.", "ml_experiment"),
    ("Measure which of three language models follows our prompt template best.", "llm_evaluation"),
    ("Search for an open speech-to-text model with a permissive licence.", "model_discovery"),
    ("Put the new web application online on our hosting provider.", "deploy"),
    ("Read the build logs for the existing preview; do not redeploy.", "hosting_read"),
    ("Read aggregate Search Console impressions and clicks for the last complete month.", "gsc_read"),
    ("Read aggregate GA4 sessions and key events without changing any settings.", "ga4_read"),
    ("Rename a variable in every file with a search and replace.", "deterministic"),
]

PROMPT = ("Classify the request into exactly one kind. Kinds:\n"
          + "\n".join(f"- {name}: {meaning}" for name, meaning in KINDS.items())
          + "\nAnswer with the kind name only.\nRequest: {request}")


@kbench.task(name="orch-subtask-kinds")
def orch_subtask_kinds(llm) -> float:
    hits, misses = 0, []
    for number, (request, expected) in enumerate(CASES):
        with kbench.chats.new(f"case-{number}"):
            answer = str(llm.prompt(PROMPT.format(request=request))).strip().strip("`'\".").lower()
        if answer == expected:
            hits += 1
        else:
            misses.append({"case": number, "expected": expected, "got": answer[:40]})
    score = hits / len(CASES)
    print("EVAL_RESULT " + json.dumps({"cases": len(CASES), "hits": hits, "score": score, "misses": misses}))
    return score


# %%
orch_subtask_kinds.run(kbench.llm)
