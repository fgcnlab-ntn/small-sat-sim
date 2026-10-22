import re
import time
from itertools import islice
import torch
import pandas as pd

from datasets import load_dataset
from transformers import AutoProcessor, Gemma3ForConditionalGeneration
from torch.profiler import profile, ProfilerActivity


# ============================================================
# Config
# ============================================================

MODEL_ID = "google/gemma-3-27b-it"
DATASET_ID = "lmms-lab/VQAv2"

NUM_SAMPLES = 100
MAX_NEW_TOKENS = 16

# FLOPs profiling 很慢，建議只 profile 前幾題
PROFILE_NUM_SAMPLES = 10

DEVICE = "cuda:0" if torch.cuda.is_available() else "cpu"


# ============================================================
# Load model
# ============================================================

print("Loading processor...")
processor = AutoProcessor.from_pretrained(MODEL_ID)

print("Loading model...")

dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32

model = Gemma3ForConditionalGeneration.from_pretrained(
    MODEL_ID,
    torch_dtype=dtype,
    device_map="auto",
)

model.eval()

print("Model loaded.")


# ============================================================
# Load VQAv2
# ============================================================

print("Loading VQAv2...")

dataset_stream = load_dataset(
    DATASET_ID,
    split="validation",
    streaming=True,
)

dataset = list(islice(dataset_stream, NUM_SAMPLES))


# print(dataset)
print("Columns:", dataset[0].keys() if dataset else [])


# ============================================================
# VQA answer normalization
# ============================================================

def normalize_answer(text):
    """
    簡化版 VQA normalization。
    正式論文 benchmark 建議改用官方 VQA evaluation script。
    """
    text = text.lower().strip()

    # remove punctuation
    text = re.sub(r"[^\w\s]", "", text)

    # remove articles
    words = text.split()
    words = [w for w in words if w not in ("a", "an", "the")]

    return " ".join(words)


def extract_short_answer(text):
    """
    避免 Gemma 回答整個句子。
    """
    text = text.strip()

    # 只取第一行
    text = text.split("\n")[0]

    # 清掉一些常見前綴
    prefixes = [
        "answer:",
        "the answer is",
        "it is",
    ]

    lower = text.lower()

    for prefix in prefixes:
        if lower.startswith(prefix):
            text = text[len(prefix):].strip()
            break

    return text


# ============================================================
# VQA accuracy
# ============================================================

def vqa_score(prediction, answers):
    """
    VQAv2 per-question score used by the official VQAEval evaluator.

    The Hugging Face sample already contains the annotator answers, so the
    official per-question consensus calculation can be reproduced without
    loading the VQA annotation files.
    """

    prediction = normalize_answer(prediction)

    gt_answers = []

    for ans in answers:

        # lmms-lab/VQAv2 的 answers 通常是 dict
        if isinstance(ans, dict):
            answer = ans.get("answer", "")
        else:
            answer = str(ans)

        gt_answers.append(normalize_answer(answer))

    if not gt_answers:
        return 0.0

    # VQAEval scores each annotator answer against the other annotators,
    # then averages those scores for the question.
    question_scores = []

    for index in range(len(gt_answers)):
        other_answers = (
            gt_answers[:index] + gt_answers[index + 1:]
        )
        matches = sum(
            prediction == answer
            for answer in other_answers
        )
        question_scores.append(min(matches / 3.0, 1.0))

    return sum(question_scores) / len(question_scores)


# ============================================================
# Prepare Gemma input
# ============================================================

def prepare_inputs(image, question):

    # 讓模型盡量輸出 VQA-style 短答案
    prompt = (
        question
        + "\nAnswer the question using only a short answer. "
          "Do not explain."
    )

    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "image": image,
                },
                {
                    "type": "text",
                    "text": prompt,
                },
            ],
        }
    ]

    inputs = processor.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        return_dict=True,
        return_tensors="pt",
    )

    # device_map=auto 時 model.device 通常可使用
    inputs = {
        k: v.to(model.device)
        if torch.is_tensor(v)
        else v
        for k, v in inputs.items()
    }

    return inputs


# ============================================================
# Normal inference
# ============================================================

@torch.inference_mode()
def run_inference(image, question):

    inputs = prepare_inputs(image, question)

    input_length = inputs["input_ids"].shape[-1]

    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()

    start = time.perf_counter()

    output_ids = model.generate(
        **inputs,
        max_new_tokens=MAX_NEW_TOKENS,
        do_sample=False,
        use_cache=True,
    )

    if torch.cuda.is_available():
        torch.cuda.synchronize()

    elapsed = time.perf_counter() - start

    # 只 decode 新生成的 tokens
    generated_ids = output_ids[0, input_length:]

    answer = processor.decode(
        generated_ids,
        skip_special_tokens=True,
    )

    answer = extract_short_answer(answer)

    peak_vram = (
        torch.cuda.max_memory_allocated() / 1024**3
        if torch.cuda.is_available()
        else 0
    )

    output_tokens = generated_ids.numel()

    return {
        "answer": answer,
        "latency": elapsed,
        "output_tokens": output_tokens,
        "peak_vram_gb": peak_vram,
    }


# ============================================================
# FLOPs profiler
# ============================================================

@torch.inference_mode()
def measure_flops(image, question):

    inputs = prepare_inputs(image, question)

    activities = [ProfilerActivity.CPU]

    if torch.cuda.is_available():
        activities.append(ProfilerActivity.CUDA)

    if torch.cuda.is_available():
        torch.cuda.synchronize()

    with profile(
        activities=activities,
        with_flops=True,
        record_shapes=True,
    ) as prof:

        output_ids = model.generate(
            **inputs,
            max_new_tokens=MAX_NEW_TOKENS,
            do_sample=False,
            use_cache=True,
        )

        if torch.cuda.is_available():
            torch.cuda.synchronize()

    total_flops = 0

    for event in prof.key_averages():
        if event.flops is not None:
            total_flops += event.flops

    return total_flops


# ============================================================
# Benchmark
# ============================================================

results = []

print()
print("=" * 60)
print("Starting benchmark")
print("=" * 60)

for i, sample in enumerate(dataset):

    image = sample["image"]
    question = sample["question"]

    gt_answer = sample.get(
        "multiple_choice_answer",
        "",
    )

    answers = sample.get("answers", [])

    inference_result = run_inference(
        image,
        question,
    )

    prediction = inference_result["answer"]

    score = vqa_score(
        prediction,
        answers,
    )

    # 只 profile 前 PROFILE_NUM_SAMPLES
    flops = None

    if i < PROFILE_NUM_SAMPLES:

        flops = measure_flops(
            image,
            question,
        )

    result = {
        "index": i,
        "question": question,
        "ground_truth": gt_answer,
        "prediction": prediction,
        "vqa_score": score,
        "latency_sec": inference_result["latency"],
        "output_tokens": inference_result["output_tokens"],
        "peak_vram_gb": inference_result["peak_vram_gb"],
        "flops": flops,
        "tflops": (
            flops / 1e12
            if flops is not None
            else None
        ),
    }

    results.append(result)

    print(
        f"[{i + 1}/{len(dataset)}]"
        f"\nQ: {question}"
        f"\nGT: {gt_answer}"
        f"\nPred: {prediction}"
        f"\nScore: {score:.3f}"
        f"\nLatency: {inference_result['latency']:.3f}s"
    )

    if flops is not None:
        print(
            f"Profiler FLOPs: "
            f"{flops / 1e12:.3f} TFLOPs"
        )

    print("-" * 60)


# ============================================================
# Summary
# ============================================================

df = pd.DataFrame(results)

accuracy = df["vqa_score"].mean()

avg_latency = df["latency_sec"].mean()

avg_vram = df["peak_vram_gb"].mean()

valid_flops = df["flops"].dropna()

avg_flops = (
    valid_flops.mean()
    if len(valid_flops) > 0
    else 0
)

print()
print("=" * 60)
print("RESULT")
print("=" * 60)

print(f"Samples:       {len(df)}")
print(f"VQA score:     {accuracy:.4f}")
print(f"Avg latency:   {avg_latency:.4f} sec")
print(f"Avg peak VRAM: {avg_vram:.2f} GB")

if avg_flops > 0:
    print(
        f"Avg FLOPs:     "
        f"{avg_flops / 1e12:.3f} TFLOPs / sample"
    )

    print(
        f"Accuracy / TFLOP: "
        f"{accuracy / (avg_flops / 1e12):.5f}"
    )


# ============================================================
# Save
# ============================================================

df.to_csv(
    "gemma3_vqav2_results.csv",
    index=False,
)

print()
print("Saved to gemma3_vqav2_results.csv")