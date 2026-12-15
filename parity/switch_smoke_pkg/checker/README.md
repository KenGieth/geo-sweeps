# Checker độc lập

Checker gốc giữ nguyên byte; chỉ đổi vị trí trong repo. Đọc [đặc tả](SPEC.md),
[kiểm duyệt từng ca](CORPUS_REVIEW.md) và [corpus](corpus/).

Từ gốc repo:

```bash
python checker/checker.py --input in.json --output out.json
python -m pytest checker/test_checker.py checker/test_benchmark.py -q
```

Thêm `--report verdict.json` để lưu kết quả, `--exhaustive` để xét mọi cặp.
Exit0: hợp lệ;1: output sai;2: input/lời gọi lỗi. Checker không tự sửa nghiệm.
Corpus giữ các input/output/expected cũ, gồm cả output cố ý sai cú pháp hoặc NaN.
`audit_corpus.py` là oracle nhỏ dùng trong test, không phải bộ chấm benchmark.
`build_corpus.py` là nguồn tạo corpus; không cần chạy lại khi dùng solver.

Harness process nằm ở [../bench/benchmark_fair.py](../bench/benchmark_fair.py).
Các lệnh qualify/export/benchmark lịch sử đã nghỉ, xem commit phục hồi trong
[cleanup log](../docs/CLEANUP_LOG.md); không dùng đường research cũ để chạy hiện tại.
