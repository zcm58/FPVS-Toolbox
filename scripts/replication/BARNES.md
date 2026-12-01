# Barnes word and face detection

Run **Tools → Reproduce Published Study → Barnes** on the extracted `eegdata.zip`. The production workflow reads the original 64-channel BioSemi BDF trials, reconstructs the 14,999-sample analysis period at 250 Hz, averages three repetitions per condition and computes the amplitude spectrum. [Study and methods](https://doi.org/10.3389/fnins.2021.602798) · [Public trial recordings and analysis recipe](https://osf.io/hkz75/) · [Independent supplementary results](https://doi.org/10.3389/fnins.2021.602798.s001)

The published analysis included ten participants. The only public version of the EEG ZIP lacks all three face trials for participant 02. The two word conditions contain all ten participants and the face condition contains nine. The archive has an aborted, one-second recording for participant 07’s second original-size word trial. Its explicitly labelled replacement contains marker 255 and the complete trial. The service checks the SHA-256 of every selected BDF. A complete available-data run reports 87 trials.

## Published and recomputed results

The versioned Letswave 6 source and the authors’ archived instructions agree on offsets 2–10 on each side of a target, pooling the bins and removing one minimum and one maximum. The article describes 19 retained neighbors and removing only the highest bin. The production run exports separate word and face results for that interpretation, using ten bins per side after skipping the immediately adjacent bin. Both analysis versions use the same raw recordings, FFT and ROIs. [Contemporary spectral noise implementation](https://github.com/NOCIONS/letswave6/blob/6bcf1b19e9f772fe582a8275bb70e7d74cc8a317/RLW/RLW_SNR.m)

| Oddball SNR | Participants in Toolbox / paper | Median, Toolbox / paper | One-sided Wilcoxon V, Toolbox / paper |
| --- | ---: | ---: | ---: |
| Faces, left | 9 / 10 | 4.366 / 3.88 | 45 / 55 |
| Faces, right | 9 / 10 | 4.698 / 4.35 | 45 / 55 |
| Original-size words, left | 10 / 10 | 1.033 / 1.05 | 30 / 29 |
| Original-size words, right | 10 / 10 | 1.006 / 1.01 | 28 / 26 |
| Large words, left | 10 / 10 | 1.216 / 1.22 | 43 / 41 |
| Large words, right | 10 / 10 | 1.050 / 1.08 | 29 / 32 |

The archived workflow reproduces the supplement's **four positive word tests out of forty**, including the per-condition and hemisphere counts (1, 0, 2, 1). The archive describes ranking SNR and the article describes ranking z-scores. Ranking z-scores in contiguous 21-bin windows gives three positive tests. The additional `article_rank_z` column applies the exclusions to the regional z-score profiles themselves. Omitting the adjacent bins and removing the largest of the 20 remaining competitors yields seven positive word tests (2, 1, 3, 1). This is a sensitivity check. Under exchangeability, a target beats the second-largest of 20 competitors with probability 2/21. For the archived workflow, the nine available participants all showed face detection bilaterally. The paper reports nine of ten. The identity of the tenth participant's response cannot be determined from those counts.

The standard recipe reproduces the published significance decisions for all four group word tests. Individual numeric group statistics differ beyond printed rounding, including right large-word SD (0.266 versus 1.59). Under the article-noise sensitivity recipe, the large-word left test crosses .05. These checks support the replicated counts and document the sensitivity of the borderline group result. The missing face recordings and absent numerical participant analysis exports limit further reconciliation.

`responses.csv` and `group.csv` contain the archived-workflow results. The `article_noise_` files contain the alternative. Each participant and condition also has an NPZ with bin frequencies, channel identities and amplitudes. `inputs.csv` records the original onset sample and file digest for each trial.
