# Kiểm duyệt bộ ca chuẩn

61 ca có đáp án viết trước. Đối chiếu GEOS/SVD, exhaustive pairs và oracle scalar độc lập: 61/61 khớp. Kiểm duyệt cục bộ bởi agent; chưa có chứng nhận BTC hoặc người kiểm định bên ngoài.

| Ca | Hợp lệ | n | Lỗi yêu cầu | Lý do |
|---|---|---:|---|---|
| empty | True | 0 | — | Spec explicitly accepts an empty placement list; n=0. |
| translation | True | 1 | — | All original vertices translated by (5,5), with margins >1. |
| integer_valued_set_id | True | 1 | — | JSON Schema treats 1 and 1.0 as the same integral value; booleans and fractional values remain invalid. |
| integer_valued_input_fields | True | 1 | — | L/W/quantity numeric values with zero fractional part are integers under JSON numeric semantics. |
| rotation_37 | True | 1 | — | Analytic SO(2) rotation 37 degrees and translation (10,10). |
| rotation_90 | True | 1 | — | Analytic SO(2) rotation 90 degrees and translation (10,10). |
| rotation_180 | True | 1 | — | Analytic SO(2) rotation 180 degrees and translation (10,10). |
| rotation_270 | True | 1 | — | Analytic SO(2) rotation 270 degrees and translation (10,10). |
| rotation_359.9 | True | 1 | — | Analytic SO(2) rotation 359.9 degrees and translation (10,10). |
| reflection | False | 0 | RIGID | Signed area reverses; an asymmetric CCW polygon cannot be matched by a proper rotation. |
| scale | False | 0 | RIGID | At least one inter-vertex distance changes by 1%; no rigid fit exists. |
| reversed_vertices | False | 0 | RIGID | Reverse correspondence is incompatible with a proper rotation of this asymmetric polygon. |
| cyclic_asymmetric | False | 0 | RIGID | Cyclic permutation of this asymmetric polygon is not a rotational symmetry. |
| missing_vertex | False | 0 | SCHEMA | Three submitted vertices cannot represent the four original vertices. |
| unknown_type | False | 0 | SCHEMA | piece_id must reference the input. |
| float_set_id | False | 0 | SCHEMA | A fractional set_id is not an integer. |
| bool_set_id | False | 0 | SCHEMA | JSON booleans are not integer set identifiers. |
| both_shape_fields | False | 0 | SCHEMA | Ambiguous polygon and circle fields on the same placement are rejected. |
| nonfinite | False | 0 | PARSE | Coordinates must be finite JSON numbers. |
| string_coordinate | False | 0 | SCHEMA | Numeric strings are not JSON numbers. |
| missing_piece | True | 0 | — | No partially present kit: completely empty output is valid. |
| extra_copy | False | 0 | KIT | Same set contains two copies when quantity=1. |
| edge_exact | True | 1 | — | Leftmost x=0; allowed lower sheet bound is -1e-6 mm. |
| edge_within_epsilon | True | 1 | — | Leftmost x=-5e-07; allowed lower sheet bound is -1e-6 mm. |
| edge_beyond_epsilon | False | 0 | BOUNDARY | Leftmost x=-2e-06; allowed lower sheet bound is -1e-6 mm. |
| rounding_small | True | 1 | — | Single-vertex perturbation 3e-07: small case has fit residual <1e-6; large case changes edge length >2e-6. |
| deformed_vertex | False | 0 | RIGID | Single-vertex perturbation 2e-05: small case has fit residual <1e-6; large case changes edge length >2e-6. |
| circle_gap_exact | True | 1 | — | Centers distance 4+gap with radii 2: surface gap=1; threshold 0.999999. |
| circle_gap_above | True | 1 | — | Centers distance 4+gap with radii 2: surface gap=1.001; threshold 0.999999. |
| circle_gap_within_eps | True | 1 | — | Centers distance 4+gap with radii 2: surface gap=0.9999996; threshold 0.999999. |
| circle_gap_below_eps | False | 0 | GAP | Centers distance 4+gap with radii 2: surface gap=0.999998; threshold 0.999999. |
| circle_touch | False | 0 | GAP | Centers distance 4+gap with radii 2: surface gap=0; threshold 0.999999. |
| circle_overlap | False | 0 | GAP | Centers distance 4+gap with radii 2: surface gap=-1; threshold 0.999999. |
| circle_boundary | False | 0 | BOUNDARY | Circle requires two finite center coordinates and must fit with its full radius. |
| circle_bad_center | False | 0 | SCHEMA | Circle requires two finite center coordinates and must fit with its full radius. |
| polygon_gap_exact | True | 1 | — | Parallel edges x=4 and x=5: gap=max(0,5-4). |
| polygon_gap_within_eps | True | 1 | — | Parallel edges x=4 and x=4.9999996: gap=max(0,4.9999996-4). |
| polygon_gap_below_eps | False | 0 | GAP | Parallel edges x=4 and x=4.999998: gap=max(0,4.999998-4). |
| polygon_contact | False | 0 | GAP | Parallel edges x=4 and x=4: gap=max(0,4-4). |
| polygon_overlap | False | 0 | GAP | Parallel edges x=4 and x=3: gap=max(0,3-4). |
| crossing_without_vertex_containment | False | 0 | GAP | Horizontal rectangle [2,10]x[5,7] crosses vertical [5,7]x[2,10]; distance 0. |
| circle_polygon_exact | True | 1 | — | Circle left edge x=5, square right edge x=4: gap=1. |
| circle_polygon_diagonal | True | 1 | — | Closest square vertex (4,4); center distance sqrt(1.2²+1.6²)=2, minus radius 1 gives gap 1. |
| circle_inside_polygon | False | 0 | GAP | Circle lies inside filled square: distance=0. |
| circle_polygon_tangent | False | 0 | GAP | Circle touches square at x=4: distance=0. |
| concave_notch_valid | True | 1 | — | L shape is union [0,12]x[0,2] and [0,2]x[0,12]; notch is empty, arms are solid. |
| concave_solid_invalid | False | 0 | GAP | L shape is union [0,12]x[0,2] and [0,2]x[0,12]; notch is empty, arms are solid. |
| incomplete_kit | False | 0 | KIT | Set has polygon but lacks its required circle. |
| nonconsecutive_set_ids | True | 2 | — | Two complete sets with IDs 1 and 7, minimum horizontal separation 6; IDs need not be consecutive. |
| intermixed_complete_sets | True | 2 | — | Set assignment is logical: all geometry is separated and each ID has one polygon and one circle. |
| invalid_json | False | 0 | PARSE | Strict JSON parsing rejects malformed input, duplicate keys and nonstandard NaN tokens. |
| duplicate_json_keys | False | 0 | PARSE | Strict JSON parsing rejects malformed input, duplicate keys and nonstandard NaN tokens. |
| json_nan | False | 0 | PARSE | Strict JSON parsing rejects malformed input, duplicate keys and nonstandard NaN tokens. |
| missing_placements | False | 0 | SCHEMA | Output must be an object containing a list of placement objects. |
| wrong_placements_type | False | 0 | SCHEMA | Output must be an object containing a list of placement objects. |
| null_output | False | 0 | SCHEMA | Output must be an object containing a list of placement objects. |
| null_placement | False | 0 | SCHEMA | Output must be an object containing a list of placement objects. |
| opt_one_square | True | 1 | — | A=16 and sheet area=16 imply n<=1, achieved by identity. |
| opt_two_squares | True | 2 | — | A=25 and sheet area=55 imply n<=2; two squares with exact 1mm gap achieve it. |
| opt_one_circle | True | 1 | — | Area bound floor(4/pi)=1; centered unit circle achieves it. |
| opt_zero_oversize_circle | True | 0 | — | Diameter 4 exceeds both sheet dimensions 3, even with epsilon: no circle can fit. |
