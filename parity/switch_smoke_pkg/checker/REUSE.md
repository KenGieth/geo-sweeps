# Nguồn đã kiểm tra và thành phần tận dụng

Theo yêu cầu ưu tiên tài nguyên có sẵn, không xây lại solver hay engine hình học.

| Thành phần | Dùng ở đây | Bằng chứng |
|---|---|---|
| Shapely 2.1.2 / GEOS | Validity, area, distance của miền polygon; STRtree sàng lọc cặp | [Distance](https://shapely.readthedocs.io/en/2.1.2/reference/shapely.distance.html), [STRtree](https://shapely.readthedocs.io/en/2.1.2/strtree.html) |
| NumPy 2.3.5 / LAPACK | SVD cho rigid alignment có det(R)=+1 | [SVD](https://numpy.org/doc/2.3/reference/generated/numpy.linalg.svd.html) |
| psutil 7.2.2 | CPU affinity; theo cây tiến trình con để dừng khi timeout | [Docs](https://psutil.io/) |
| Sparrow / spyrrow 0.10.0 | Solver strip packing đã nghiên cứu và cài ở thư mục trước | [Sparrow](https://github.com/JeroenGar/sparrow), [spyrrow](https://github.com/PaulDL-RS/spyrrow) |
| PackingSolver Windows | Dùng lại binary đã tải và adapter trước; không build C++ lại | [Irregular solver](https://fontanf.github.io/packingsolver/irregular.html) |
| CG:SHOP official pyutils24 | Nghiên cứu cách phân biệt file lỗi, nghiệm lỗi và xác minh batch; không dùng nguyên checker vì bài khác | [Official repository](https://github.com/CG-SHOP/pyutils24) |
| JSON Schema numeric semantics | Bổ sung ca integer-valued number như 1.0; vẫn loại boolean và phân số | [Numeric types](https://json-schema.org/understanding-json-schema/reference/numeric) |

Đã tải snapshot docs Shapely, NumPy, GEOS FAQ, JSON Schema, psutil và README/verify.py của pyutils24 trong sources/. Đường thử CG-SHOP/cgshop2024-pyutils ban đầu trả 404; đã tìm đúng repo CG-SHOP/pyutils24. Không coi trang lỗi là nội dung đã đọc.

## Vì sao không dùng nguyên checker CG:SHOP?

CG:SHOP 2024 là maximum-value polygon packing, chỉ tịnh tiến với dữ liệu/định dạng riêng, không phải xoay liên tục + hình tròn + khe 1 mm + bộ hoàn chỉnh. Package dùng native CGAL và có yêu cầu build riêng. Mang nguyên kết quả verify của nó sang đề này sẽ không kiểm tra đúng hợp đồng. Dùng thư viện hình học có sẵn và viết lớp kiểm tra theo đề là phần tích hợp cần thiết.

Không sao chép code pyutils24 vào checker; bản tải chỉ là tài liệu tham khảo. Không nhận rằng checker GEOS/double là exact-arithmetic CGAL. [GEOS FAQ](https://libgeos.org/usage/faq/) nêu rõ hình học được biểu diễn bằng IEEE-754 double; checker bám epsilon 1e−6 mm của đề, không thay bằng khẳng định exact vô hạn.

## Phần mới thực sự phải viết

- Schema/output correspondence theo đề, rigid fit, bộ hoàn chỉnh và quy tắc tính điểm.
- Corpus 61 ca có expectation độc lập với checker; audit bằng cách tính scalar nhỏ và xét mọi cặp.
- Quality gate gắn hash, bộ chạy tuần tự và tách timeout/process error/invalid output khỏi nghiệm đúng.

Không thêm thuật toán tối ưu, không thay hạt giống/hyperparameter của source solver, không tải checkpoint hay huấn luyện ML/RL trong nhiệm vụ này. Budget và CPU affinity được đổi rõ ràng ở harness cho phép so mới, nên không trộn số đo với benchmark trước có tài nguyên CPU khác.
