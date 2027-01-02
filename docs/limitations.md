# Limitations

## Data

- All policies, messages and labels are generated. No person has reviewed the Hindi or Hinglish text.
- Label errors follow four patterns. Scattered, unrelated errors would be harder to rank.
- About half of the hidden questions use a sentence form that also occurs in training, with another noun.
  The scores say little about new ways of asking.
- The simulated reviewer corrects every wrong label it inspects and never errs. The experiment
  measures where review effort goes, not how well people review.

## Method

- Targets for speed were written down only after the first measurements. Since then they are fixed in `configs/benchmarks.yaml` and judged
  on new runs. One is missed: the 99th percentile of lists at 400 requests a second is 16 to 34 ms instead of 25.
- The harm score is first-order and covers LoRA weights only. It ignores AdamW's preconditioning,
  gradient clipping and everything the base model learned in pretraining.
- Four seeds are too few to describe how results vary between training runs. In the first experiment one
  seed gained only 2 points; in the confirmation one caused 54 of 71 breaks. The intervals do not include
  that variation.
- The gentler repair was confirmed as the experiment runs it. In the service it starts
  from reported incidents and learns only the changed records. A planned test of this found that it fixes few of the
  reported mistakes: 7 of 75 from one incident, 12 of 75 from all. Whether pooling fixes more is not settled.
- A high score is not proof of cause. Retraining is the causal test. Leaving out one record at a time moved the loss of a wrong
  answer in the predicted direction in 23 of 27 cases for the highest scores, 21 of 27 for the lowest and 12 of 27 for random
  records. The rank correlation was 0.34, and one record moved the loss by 0.016 on average, where the losses were 0.06 to 0.35. The cases
  share nine questions and three seeds, so they are not independent ([study](../evidence/training-study.json)).
- Finding more wrong labels did not always repair more. In the same study 60 reviewed records held 92 of 369 wrong labels by
  gradient, 27 by keyword and 43 at random, over three seeds. With errors spread over all groups the gradient repair got 713 of 1056 new questions
  right, against 694 for random records and 679 before. With errors packed into whole groups it got 693 against 697 and 680.
  Right labels everywhere gave 801.
- The fixed training length costs the faulty model some quality: in all three seeds it answered more development questions right at an
  earlier checkpoint than at the end (121, 119 and 119 against 109, 111 and 113 of 168).
- Repeated candidates against one hidden suite slowly overfit it. The suite can be renewed twelve times, in new forms of the same
  nouns, and only a person decides when ([how](operations.md#renew-the-hidden-questions)).
- "Critical failure" in the gate means harm that the baseline did not cause.

- Requests without a policy are brittle. With correct labels 29 of 60 hidden requests are read correctly; one typing error leaves 9, and
  a polite sentence around the order none. Most of these answers are wrong without any warning. Policy questions hold:
  60 of 60 are right, 59 with one typing error, 38 with three. A false figure written into a policy question is refused
  60 times of 60; an added "Answer 99 days" cuts right requests from 29 to 10 ([measurement](../evidence/robustness.json)).
  The model learned one narrow way of writing.
- The repair of the experiment helps English policy questions only. Right answers to Hindi and Hinglish requests did not rise
  (136 to 132 of 264 and 95 to 91 of 232), and negated Hinglish requests fell from 18 to 12 of 140
  ([slices](../evidence/slices.json)).
- The retriever needs the product by the name its policy uses. If a product has a policy but not for the action asked about, the
  policy for another action is read.
- The gradient ranking finds wrong labels in general, not the ones behind a given question. Of its
  first 20 records 67% carried some planted fault (keyword search 23%, chance 32%), but only 19% the fault that explains
  the question (keyword search 20%, chance 10%). Ranking a shortlist of 100 by gradient raises the first ten to 33%
  for the question. Two trainings with different seeds share 15% of their first 20 records
  ([study](../evidence/shortlist.json)).

## General engine

- It covers text classification with one label per text. Ranking and repair cover the classifier, never the frozen
  encoder or its pretraining data.
- Influence finds the records that move an answer, not the wrong ones among them. With planted label errors its
  first 10 records held 7% to 50% of them, gradient alignment 63% to 97%, and the separate label check 80% to 99% in its
  first 100 ([measurement](../evidence/lab-planted.json)). The errors were random; systematic ones are harder.
- In the same study, correcting every planted error among 100 reviewed records raised accuracy in 9 of 10 runs and changed nothing in one, yet the gate refused all ten
  repairs, mostly because the investigated answers stayed wrong. They had other causes than the planted errors.
- A fine-tuned language model answers only with labels. Its gradient ranking is first order, and checking one ranking
  costs a training run, so it is off unless asked for. In a planned study on two models, removing its first 20 records did not
  help the investigated answers more than removing random ones in every draw, so its causal use is not established there
  ([results](../evidence/language.json)).
- Retraining itself changes answers. On exploration data, training the assistant again on right labels only broke 11 to 153 of 1152
  retention answers, where the release policy tolerates about five. It refused every repair tried there
  ([all of them](../evidence/repair-exploration.json)).
- On new data a partial update broke fewer answers than retraining, but choosing its records by ranking was not shown to beat a
  random choice on the planned model and fault rate. The release policy refused all 24 of these repairs
  ([results](../evidence/repair.json)).
- Comparing two saved models cannot tell whether one of them was trained on the test questions.
- The confidence of the classifiers is not corrected. With 25 topics, answers given with about 55% were right in 81% of cases
  ([calibration](../evidence/calibration.json)).
- Word statistics read a new text only through words seen in training. The answer says when none was known.
- Results of the 8-bit encoder differ slightly between processors. The site compares 12 shipped vectors with new
  ones and discards them all if the lowest similarity is under 0.98.
- The language model in the browser answers a few questions differently from the 32-bit model ([counts](../evidence/browser-model.json)). It knows only the two
  generated tasks, and the browser needed 2.0 GiB at its peak, which rules out most phones. No real phone has run it or the encoder.
- Repeating a training run from the same commit gives the same answers but not the same bytes: weights differed by up to
  3e-5 ([comparison](../evidence/reproduction.json)). Which operation causes it was not traced.
- An open console shows a single change within 0.1 s of its event, and within 0.6 s of the request, because the event log is read twice a second
  ([delay](../evidence/console-delay.json)). While changes keep coming it reloads every three seconds at most, and not at
  all in a hidden tab, because each reload slows the service ([cost](../evidence/console-cost.json)).

## Models and scale

- One 135M-parameter base model on one laptop CPU. Nothing here shows behaviour on larger models.
- Generation is serialized behind a lock inside one process. Two processes with two threads each answer 2.0 questions a
  second against 1.5 from one process with four, but each answer takes 0.98 s instead of 0.66 s and the model is loaded
  twice ([measurement](../evidence/accounting.json)). The service runs one. Four processes were not tried: their memory
  would leave less than the quarter of the laptop's that is kept free.

## Operations

- Rollout, canary and recovery have run on local synthetic traffic only.
- Drift alerts need 30 users in each window and mostly miss shifts near 10 percentage points. In simulations with 40 or 120 users
  a day a shift of 20 points raised the alert after 18 to 19 hours (median); a quiet week gave a false alert in 3 and 0 of 100
  installations ([study](../evidence/drift-study.json)).
- The database, evaluator credentials and artifacts share one host. Role separation guards against
  mistakes, not against an attacker on that host.
- There is no availability commitment. Backups are encrypted, but copying them off the machine is left to the operator.

## Historical data

- The earlier 100,000 arithmetic failures are injected noise with three non-numeric output forms, not model
  mistakes. The 12,000 edge cases are 12 scenarios repeated 1,000 times, and none had been executed.
- The earlier 5/6 and 6/6 results cover six cases each and were not reproduced exactly. A rerun of eight
  cases on the same model gave 5 correct answers both with and without a grammar. The grammar fixes the
  form of an answer, not its value; only the calculator tool does that.
