# Outcome measurement and step attribution for agent search calls

## What this means for our design

- Declared checkpoints are the right primitive, but the useful ones are the ones the customer's own system can verify (a reply arrived, a record was written, a user clicked accept). Everything the industry bills on is verified by an event the customer's product emits, not by the vendor's opinion. Make "evidence" a required field on every checkpoint.
- Copy Algolia's mechanism: every search returns a `queryID`-style handle, and later outcome events must quote it. That one join key is what makes credit assignment cheap and auditable. Without it, attribution turns into guessing from timestamps.
- Use cheap rule-based attribution first (which results were later cited, opened, or used as input to the next call), and keep counterfactual methods (leave-one-out, Shapley) for offline audits. They are expensive and noisy.
- Attribution is not causal credit. A search that fed a checkpoint was "used", not necessarily "necessary". Report usage and counterfactual lift as separate numbers.
- Learning should start as a bandit or provider-routing policy with logged propensities (randomise a few percent of calls from day one). Without logged propensities you cannot do off-policy evaluation later, and that is hard to retrofit.
- Offer checkpoint types by trust level: verified (external event), judged (LLM judge with quoted evidence), self-reported (agent says so, lowest weight, never billed on).

## 1. Outcome-based products: who declares, who verifies

Intercom Fin charges $0.99 per outcome, and counts one when a conversation reaches "confirmed resolution" (customer says something affirmative like "that helped") or "assumed resolution" (customer leaves without asking for more help) ([Intercom Fin outcomes](https://fin.ai/help/en/articles/13975800-fin-ai-agent-outcomes), [pricing](https://fin.ai/help/en/articles/13975800-fin-pricing-outcomes)). The vendor defines the outcome, and the signal is the end customer's behaviour. One page gives a 24-hour silence window for "assumed"; sources differ, so check the current doc. The assumed state is the weak point: silence is not satisfaction.

Sierra describes outcome pricing (no charge for most unresolved conversations) in its [blog](https://sierra.ai/blog/outcome-based-pricing-for-ai-agents). Outcomes such as a resolved conversation, saved cancellation or upsell are described only in secondary sources ([Sacra](https://sacra.com/chat/h/b671f19e-623a-479f-a438-3bf4cc0fa01f/)), and the exact definitions appear to be negotiated per contract. I found no published definition. Thin evidence.

Zendesk uses automated resolutions and now resolution tiers funded by an allowance; if a customer disagrees with the tier assigned, the documented path is to contact Zendesk support ([Zendesk tiers](https://support.zendesk.com/hc/en-us/articles/9570369117338-About-automated-resolution-tiers)). No public appeal process found. Salesforce Agentforce sidesteps the problem: Flex Credits bill per action (20 credits, about $0.10) rather than per outcome ([Salesforce press release](https://www.salesforce.com/news/press-releases/2025/05/15/agentforce-flexible-pricing-news/?bc=HA)), so there is nothing to dispute beyond whether the action ran.

Paid.ai sells billing infrastructure for agent makers (outcome, usage, hybrid, revenue share) with examples like a resolved ticket or a qualified lead ([TechCrunch](https://techcrunch.com/2025/09/28/paid-the-ai-agent-results-based-billing-startup-from-manny-medina-raises-huge-21m-seed)). Coverage notes that probabilistic outcomes invite billing disputes and that pure outcome billing is rare, with hybrids (subscription plus outcome fee) dominant ([WebProNews](https://www.webpronews.com/paid-raises-21m-for-outcome-based-ai-agent-billing-platform)). I found nothing usable on Metronome or Chargebee outcome verification; treat that as a gap.

Pattern: the vendor writes the definition, the end user's observable behaviour is the verifier, and disputes go to support rather than through a formal process. For us the buyer is the agent builder, so the equivalent is a customer-declared checkpoint verified by their own event.

## 2. Observability and eval tools

Langfuse stores every evaluation as a score attached to a trace, observation, session or dataset run, with an optional comment for reasoning. User feedback such as thumbs and stars is posted from application code as a score. Online LLM-as-judge works through rules (filters, sampling rate, evaluators) over live traces, and a trace is scored after about 10 minutes of inactivity by default ([scores](https://langfuse.com/docs/evaluation/evaluation-methods/scores), [online evals](https://langfuse.com/docs/evaluation/get-started/online.md)). So Langfuse has score-on-span but no checkpoint or goal concept.

LangSmith lets feedback attach to any run (span), not only the root, via the run ID ([LangSmith annotate](https://docs.langchain.com/langsmith/annotate-traces-inline)). Same story: free-form feedback keyed to a span, no automatic propagation from outcome to upstream spans.

OpenTelemetry's GenAI conventions define a `gen_ai.evaluation.result` event with name, score value and label, intended to be parented to the GenAI operation span being evaluated. It is still in Development status ([OTel events spec](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-events/), [CloudWatch usage](https://docs.amazonaws.cn/AmazonCloudWatch/latest/monitoring/omni-agents-bring-your-own-evaluation-results.html)). This is the closest standard shape for "outcome attached to a span", and worth emitting for interoperability.

Braintrust, Arize Phoenix, Helicone, AgentOps and W&B Weave: my searches did not return their docs on span-level scoring, so I make no claims. Flag as unverified. The general finding holds for the ones I did read: all of them let you attach a score to a span, and none of them propagates a final outcome back to earlier spans. That step is left to the user, which is the gap this product fills.

## 3. Step-level credit assignment research

Benchmarks already use checkpoints. TheAgentCompany splits each task into weighted checkpoints and gives partial credit ([paper](https://arxiv.org/html/2412.14161v2)); a third-party listing gives a combined score of half partial progress and half full completion ([alphaxiv](https://alphaxiv.org/benchmarks/carnegie-mellon-university/theagentcompany)). AgentBoard defines a progress rate over ordered, human-annotated subgoals, because success rate hides near-misses ([AgentBoard](https://arxiv.org/abs/2401.13178)). tau-bench grades by comparing the final database state to the expected one, and adds pass^k for consistency across repeated trials ([tau-bench](https://arxiv.org/abs/2406.12045)). The lesson: checkpoints are set by task designers up front and checked against state, not by the agent's claim.

Process reward models score each reasoning step; surveys cover data generation, PRM training and use in RL ([PRM survey](https://arxiv.org/abs/2510.08049v2)). A 2026 survey of 47 credit-assignment methods exists ([arXiv 2604.09459](https://arxiv.org/html/2604.09459v2)), single author, so lower confidence. A paper on step-level credit for agentic search exists ([arXiv 2605.29697](https://arxiv.org/pdf/2605.29697)); I did not read it, but it is directly on topic and worth a proper read.

Attributing an answer to retrieved documents: ContextCite, leave-one-out (AttriBoT approximates it cheaply, [arXiv 2411.15102](https://arxiv.org/pdf/2411.15102v2.pdf)), and Shapley variants. A comparison on RAG found Kernel SHAP and ContextCite track exact Shapley values closely (over 0.95 correlation with 100 samples) but that all methods favour documents appearing early in context, and that log-likelihood utility is non-additive ([arXiv 2507.04480](https://arxiv.org/html/2507.04480v1)). ContextCite-style methods were reported to cost 15 to 30 times the original generation, per the follow-up literature cited in that thread. MaxShapley gets linear cost with a decomposable utility ([arXiv 2512.05958](https://arxiv.org/html/2512.05958v1)). Practical reading: counterfactual attribution is fine for sampled audits, too costly per request, and biased by position and synthesis (documents that matter only in combination get under-credited).

## 4. Learning which searches pay off

Algolia is the closest production analogue. Events must carry a `queryID`; conversions can inherit it by matching user, index and object; events count only within one hour of the search; Dynamic Re-Ranking needs at least 20 clicks or 2 conversions per record over 30 days; and it caps one click and one conversion per user per query and record to limit manipulation ([Algolia support](https://support.algolia.com/hc/en-us/articles/13979570031889-Which-events-are-used-for-Dynamic-Re-ranking-in-Algolia), [queryID guide](https://www.algolia.com/doc/guides/sending-events/guides/queryid.md)). Direct transfers: join key, attribution window, minimum-evidence threshold, dedupe. The one-hour window is too short for our "reply received" checkpoint, so windows must be per checkpoint type.

Counterfactual learning to rank corrects position bias in clicks with inverse propensity weights from a click model ([Joachims et al. 2017](https://www.cs.cornell.edu/~schnabts/downloads/joachims2017ltr.pdf)), and the same IPS machinery evaluates a new policy from logs of an old one, provided propensities were logged ([Joachims 2024 follow-up](https://cs.cornell.edu/~tj/publications/buchholz_etal_24a.pdf)). Our analogue of position bias is selection bias: an agent only gets outcomes for searches it ran, and only some results get read. Concrete policies it enables: a provider-routing bandit (Crustdata vs Exa per query type, reward = checkpoint reached) and a query-rewrite policy scored offline on logged data. I did not find a published system doing exactly this for agent tool calls; this part is design inference, not a known result.

## 5. Generating checkpoints, and keeping them honest

Rubrics as Rewards generates per-prompt checklist rubrics with a strong LLM, guided by reference answers, and uses them as the reward in RL; expert-guided rubrics did best ([arXiv 2507.17746](https://arxiv.org/html/2507.17746v2), [Scale summary](https://scale.com/blog/rubrics-as-rewards)). A later paper, "Rubrics from the Task, Verdicts from Evidence", argues for tool-augmented judges that must find evidence ([arXiv 2610.18766](https://arxiv.org/pdf/2610.18766)); I only saw the title, so low confidence. The pattern: generating criteria from the task description works, but the verdict needs evidence outside the generator.

Practical honesty rules for us, drawn from the sources above and my own inference:
1. Each checkpoint declares a type (verified event, judged, self-reported) and what evidence will prove it. Fin and tau-bench both verify against external state or customer behaviour.
2. Checkpoints are declared before the work starts and locked, so an agent cannot choose easy ones after the fact.
3. Weights are set by the customer, as in TheAgentCompany.
4. Judge-based checkpoints must quote the supporting span of the tool result; the judge sees the evidence, not the agent's summary.
5. Sample some self-reported checkpoints for human or external verification, and downweight agents whose claims fail audit. Fin's "assumed resolution" shows what happens when an unverified proxy is billed on.

## Evidence gaps

Sierra's contract definitions, Metronome and Chargebee, Braintrust, Phoenix, Helicone, AgentOps and Weave were not covered. No source found for agents defining their own checkpoints in production; that is the novel part of the idea and should be treated as unproven.
