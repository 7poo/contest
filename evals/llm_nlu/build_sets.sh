#!/bin/sh
# Rebuild every generated case file from its seed (texts are deterministic; expectations follow the generator).
set -e
cd "$(dirname "$0")/../.."
gen="uv run --frozen python -X utf8 evals/llm_nlu/generate_holdout.py"
$gen --seed 9101
$gen --seed 9202 --variant b
$gen --seed 9303 --variant b --purchases 45 --generated-only --out cases_final_generated.json  # + hand-written fin-* cases kept in cases_final.json
$gen --seed 9404 --variant b --purchases 45 --generated-only --id-prefix b --out cases_final2.json
$gen --seed 9505 --purchases 45 --generated-only --id-prefix a --out cases_final2.json --append
$gen --seed 9606 --variant b --purchases 45 --generated-only --id-prefix b --out cases_final3.json
$gen --seed 9707 --purchases 45 --generated-only --id-prefix a --out cases_final3.json --append
$gen --seed 9808 --variant b --purchases 45 --generated-only --id-prefix b --out cases_final4.json
$gen --seed 9909 --purchases 45 --generated-only --id-prefix a --out cases_final4.json --append
$gen --seed 10101 --variant b --purchases 45 --generated-only --id-prefix b --out cases_final5.json
$gen --seed 10202 --purchases 45 --generated-only --id-prefix a --out cases_final5.json --append
$gen --seed 10303 --variant b --purchases 45 --generated-only --id-prefix b --out cases_final6.json
$gen --seed 10404 --purchases 45 --generated-only --id-prefix a --out cases_final6.json --append
