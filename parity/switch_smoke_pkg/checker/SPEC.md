# Đặc tả checker độc lập v1.0.1

Nguồn hợp đồng: `../IT_Hackathon_2026_20261205/sources/02_problem.txt`, trích từ [đề BTC](https://drive.google.com/file/d/1njmnKPSuhtUYkZwaulVTtCOkXdtalkSG/view). Đây là cách triển khai cục bộ; chỉ BTC mới xác định tương thích cuối cùng với checker chính thức.

## Những thành phần được tận dụng

- **Shapely 2.1.2 / GEOS**: polygon validity, orientation, area, distance and STRtree. [Distance docs](https://shapely.readthedocs.io/en/2.1.2/reference/shapely.distance.html), [spatial-index docs](https://shapely.readthedocs.io/en/2.1.2/strtree.html).
- **NumPy 2.3.5 / LAPACK SVD**: khớp phép quay tịnh tiến bằng orthogonal Procrustes với determinant +1. [API](https://numpy.org/doc/2.3/reference/generated/numpy.linalg.svd.html).
- **psutil 7.2.2**: giới hạn CPU affinity và dừng đúng cây tiến trình đã khởi chạy khi hết hạn. [Documentation](https://psutil.io/).
- **Solver/binary đã có từ nghiên cứu trước**: Sparrow qua spyrrow 0.10.0 và PackingSolver Windows. Không xây lại engine tối ưu, không viết lại thư viện hình học.

Mã mới là lớp kiểm tra đúng hợp đồng, bộ ca có đáp án/giải thích và bộ chạy benchmark. Oracle scalar nhỏ trong audit_corpus.py chỉ đối chiếu các ca kiểm thử nhỏ; không dùng nó làm engine chấm dữ liệu lớn.

## Quy tắc và bằng chứng kiểm thử

| Quy tắc | Cách thực hiện | Ca tiêu biểu |
|---|---|---|
| Output là JSON hợp lệ | Từ chối duplicate keys, NaN/Infinity, cú pháp lỗi; yêu cầu placements là list | invalid_json, duplicate_json_keys, json_nan |
| Giá trị nguyên | Chấp nhận 1 và 1.0; từ chối boolean/fraction/string; chuẩn hóa thành int | integer_valued_set_id, integer_valued_input_fields, bool_set_id, float_set_id |
| Đúng loại và số đỉnh | Tra input theo piece_id; cùng số đỉnh và correspondence theo thứ tự | unknown_type, missing_vertex, cyclic_asymmetric |
| Xoay và dời, không scale/lật | Khớp SVD, ép det(R)=+1; max Euclidean residual ≤ 1e−6 mm | rotation_37, reflection, scale, deformed_vertex |
| Kiểm tra trên bản khớp hình gốc | Dựng polygon từ tọa độ gốc sau phép quay chính xác và dời; không dùng hình bị biến dạng do in số | rounding_small |
| Hình tròn thật | Tâm + bán kính gốc; không buffer hay polygon hóa circle để chấm | circle_gap_exact, circle_polygon_diagonal |
| Biên vải | bounds nằm trong [−eps,L+eps]×[−eps,W+eps] | edge_exact, edge_within_epsilon, edge_beyond_epsilon |
| Khe mọi cặp | polygon distance; circle distance trừ bán kính; yêu cầu ≥ 1−eps | polygon_gap_exact, circle_gap_below_eps |
| Hình giao/bao chứa | Filled-polygon distance; giao, tiếp xúc hoặc containment đều có distance 0 | crossing_without_vertex_containment, circle_inside_polygon |
| Đa giác lõm | Tính trên hình thật, không convex hull/hộp bao để kết luận va chạm | concave_notch_valid, concave_solid_invalid |
| Đúng đủ bộ | Counter theo set_id bằng quantity từng loại; không yêu cầu các bộ ở gần nhau | incomplete_kit, extra_copy, intermixed_complete_sets |
| ID bộ không cần liên tiếp | Đếm số giá trị set_id khác nhau; gán kiểu số nguyên | nonconsecutive_set_ids |
| Empty output | Hợp lệ, n=0, WA=LW | empty, opt_zero_oversize_circle |
| Một lỗi hủy toàn nghiệm | valid=false, n=0, WA=LW; vẫn lưu lỗi cụ thể | toàn bộ ca invalid |
| Không bỏ sót cặp do chỉ mục | Đối chiếu STRtree với exhaustive pairs trên corpus | test_index_and_exhaustive_agree |
| Không dùng solver làm trọng tài | checker không import pipeline, spyrrow hay adapter | test_no_solver_imports |

Giá trị nguyên theo [JSON Schema numeric semantics](https://json-schema.org/understanding-json-schema/reference/numeric). Đây là diễn giải định dạng rõ ràng, không phải một kiểm chứng rằng BTC dùng JSON Schema. Quy tắc dữ liệu đầu vào cho phép L/W nhỏ để kiểm thử toán học; benchmark BTC dùng đúng 6000×1500. Giới hạn 30 loại, 40 mảnh/bộ và 3–256 đỉnh được kiểm tra.

## Công thức khớp và khoảng cách

Cho ma trận đỉnh nguồn X và đỉnh nộp Y, trừ trung bình từng tập, tính H=XᵀY=UΣVᵀ, lấy R=UVᵀ theo quy ước row-vector; nếu det(R)<0, đảo cột cuối U rồi tính lại. Bản khớp là X_centered R + mean(Y). Kiểm tra từng sai lệch Euclid ≤ 1e−6. Đây cùng bài toán khớp proper rotation với công thức số phức trong đề; audit dùng công thức số phức riêng để đối chiếu.

Khoảng cách:

- polygon–polygon: GEOS distance của hai miền kín, không chỉ đường viền.
- circle–circle: max(0, khoảng cách tâm − r1 − r2).
- circle–polygon: max(0, khoảng cách từ tâm tới miền polygon − r).

STRtree chỉ sàng lọc cặp hộp bao có thể cách nhau dưới 1 mm. Cặp nào vi phạm khoảng cách thật cũng phải nằm trong danh sách ứng viên này. Chế độ `--exhaustive` bỏ chỉ mục, xét tất cả cặp để kiểm tra lại khi cần.

## Mức kiểm duyệt

61 ca có expectation viết trước, từng ca có lý do hình học/định dạng. Các ca được đối chiếu bằng:

1. Checker GEOS/SVD.
2. Cùng checker nhưng exhaustive pair scan.
3. Oracle scalar nhỏ không import checker/NumPy/Shapely/solver, dùng complex rotation và các công thức điểm–đoạn/cắt đoạn/inside cơ bản.
4. 200 phép quay/dời ngẫu nhiên cố định seed, 200 ảnh gương và 200 phép scale; proper rotations phải hợp lệ, ảnh gương/scale của polygon bất đối xứng phải bị loại.

`artifacts/corpus_audit.json` ghi rõ kiểm duyệt bởi agent tại máy, **không phải chứng nhận BTC hoặc kiểm định con người độc lập**. Hai cách tính đồng ý trên một tập hữu hạn không chứng minh không có lỗi ở mọi hình học. Các ca sát ngưỡng được thiết kế có khoảng cách tới ngưỡng đủ lớn so với sai số double; chưa kết luận về từng ULP đúng tại ngưỡng.

## Phân biệt lỗi input, output và lỗi chạy

- Input không hợp lệ: CLI exit 2, `INPUT_ERROR`; không quy thành điểm 0 của solver.
- Output lỗi: CLI exit 1, valid=false, n=0 và WA=LW.
- Output đúng: CLI exit 0, n/WA tính từ hình gốc.
- Timeout/process error/missing output: harness cho điểm 0 ngay cả khi có file output hợp lệ được ghi muộn.
- Thời gian chấm độc lập được báo riêng, không cộng vào thời gian solver; phần checker nội bộ của solver, đọc input và ghi output vẫn nằm trong ngân sách solver.
