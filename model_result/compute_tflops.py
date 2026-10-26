import csv
from pathlib import Path

csv_path = Path(__file__).with_name("gemma3_vqav2_results.csv")

with csv_path.open(newline="", encoding="utf-8") as csv_file:
    rows = list(csv.DictReader(csv_file))[:10]

tflops_values = [float(row["tflops"]) for row in rows]
average_tflops = sum(tflops_values) / len(tflops_values)
print(average_tflops)

with csv_path.open(newline="", encoding="utf-8") as csv_file:
    rows = list(csv.DictReader(csv_file))

acc = [float(row["vqa_score"]) for row in rows]
avg_acc = sum(acc) / len(acc)
print(avg_acc)
