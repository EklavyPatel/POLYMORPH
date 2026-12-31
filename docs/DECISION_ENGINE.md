# Module recommendations, policy 1.0

The pure function `polymorph.decision.decide` consumes one current result per target after identity, revision, hash and provenance validation against its stored request. No AI call participates in ranking. Re-evaluate the same results to compare policies without generation. Always inspect the rejection list and evidence references before accepting a recommendation.

## Gates

A valid original baseline and at least one comparable alternative are necessary. Compare only matching project, module, original hash, interface and test contract, verification scope, hardware, benchmark configuration, fixture digest and behavior test count. Require compiler version metadata. Each implementation must compile, pass all behavior checks, satisfy the interface, exercise integration successfully and pass safety checks without open findings. Require formal success for Rattle. Even optional proof failures block selection. Missing, failed or incomplete mandatory evidence cannot be offset by points.

This demo requires measured runtime and memory, at least 30 samples and reported relative uncertainty no greater than 10%. These cutoffs are engineering policy. Uncertainty estimation belongs to the testing service. Missing metrics are never replaced with invented measurements. No eligible comparison yields INSUFFICIENT_EVIDENCE and retains original files. This says nothing about correctness of the original.

## Presets

| Policy | Runtime | Safety | Memory | Formal | Maintainability | Compilation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BALANCED | 30 | 25 | 15 | 15 | 10 | 5 |
| PERFORMANCE_FIRST | 55 | 15 | 10 | 10 | 5 | 5 |
| SAFETY_FIRST | 15 | 50 | 10 | 15 | 5 | 5 |
| MEMORY_FIRST | 15 | 15 | 50 | 10 | 5 | 5 |
| VERIFICATION_FIRST | 15 | 20 | 5 | 50 | 5 | 5 |
| LOW_MAINTENANCE | 15 | 20 | 10 | 10 | 40 | 5 |

CUSTOM accepts finite nonnegative weights up to one million, at least one positive. Use lowercase keys matching the column headings and omit unweighted metrics. Named presets take no weights.

1. Keep metrics with positive weight and data for **every** eligible implementation including the original. Divide each surviving weight by their sum. No shared weighted metric yields insufficient evidence. A safety pass remains mandatory even when safety coverage cannot be compared.
2. For integrated median runtime in milliseconds, peak memory in bytes and compilation milliseconds, divide the smallest observed value by the implementation's value. These ratios lie in (0,1]. For safety and formal coverage use reported fractions directly. Formal coverage requires approved properties and passing proof. Maintainability uses the externally reviewed fraction of rubric items passed. The rubric must include toolchains, dependencies, build steps and maintenance burden. Additional counts appear in the report. Missing review is disclosed, with no numerical guess.
3. Multiply each normalized metric by its effective weight. Sum contributions and round to 12 decimal places. Higher scores rank first. A candidate must strictly beat the original. Equal alternatives resolve by ascending target name. Inserting another eligible alternative can change the minimum or common metrics, so retain the full comparison set.
4. For integrated median runtimes T and relative uncertainty u, compute a conservative improvement bound `1 - T_candidate*(1+u_candidate)/(T_original*(1-u_original))`. Require at least 0.05 by default when only runtime improves among weighted comparable metrics. The configurable threshold ranges from zero to one. Integrated measurements include startup, serialization and language boundaries. The reported overhead is already included and is never subtracted twice. This bound assumes the supplied intervals hold and is not itself a statistical confidence interval.
5. Keep the original if no candidate qualifies. A successful real comparison has MODERATE confidence pending human approval and whole-project testing. Unrankable and simulated results have LOW confidence. Simulations may show a separate simulated_selection but always retain original in selected. Mixed simulated and real results cannot be ranked.

A module recommendation is advisory. It neither certifies a deployed system nor establishes formal properties beyond the recorded scope.
