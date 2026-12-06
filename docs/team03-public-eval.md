# Team 03 · Public Eval reproduction

Team 03 submits an audio-and-draft system. SenseVoiceSmall proposes CTC beam alternatives and transcribes five speed views. A logistic classifier considers agreement, CTC score differences, and a short edit's shape. Released draft, Whisper, and Qwen3-ASR outputs supply agreement signals. ASR weights are unchanged. The classifier and threshold were chosen by five-fold cross-validation on Train 472 and refitted on Train alone.

Public Eval, 409 utterances, ko-correction-v2. Micro CER **1.2802748989%** (231 / 18,043), clean-character harm **0.3236633901%**. The kit ships reference-blind public inference caches and replay code. It does not include model weights, audio, or any private Test material. Model pretraining exposure to Zeroth Korean is unknown.

Use Python 3.14 with the versions in requirements.txt. Download the manifests from the [public tye-ko-asr-v2 release](https://github.com/jhparktime/TURST-YOUR-EARS/tree/09189305cf2e2ef35c999320333c20f9c5d6b5d8/datasets/tye-ko-asr-v2). From this directory:

    python -m pip install -r requirements.txt
    OPENBLAS_NUM_THREADS=1 python reproduce.py --public /path/to/datasets/tye-ko-asr-v2

The script fits on Train, reproduces the expected Public Eval CSV byte-for-byte, then verifies the score with the organizer's evaluator. Input, model, and policy hashes are recorded in the included inference and evaluation receipts.

Korean audio and reference transcripts originate from Zeroth Korean (CC BY 4.0), curated by the Trust Your Ears challenge. The public model revisions are recorded in the cached runs.

[Download the reproduction kit](https://jhparktime.github.io/TURST-YOUR-EARS/downloads/team03-core-logistic-reproduce.zip).
