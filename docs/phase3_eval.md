# Phase 3: kết quả và việc còn lại (ghi ngày 2026-12-14)

Trạng thái: code đã xong, test offline qua hết, **chưa commit**. Chất lượng báo cáo **chưa chứng minh được là tốt hơn** trước khi sửa.

## Đã đổi

| File | Thay đổi |
|---|---|
| `investigate_cte.sql` | Bước 6: lấy thêm tin trả lời trực tiếp của mọi tin đã truy hồi. |
| `investigator.py` (prompt) | `root_cause.summary` phải nêu ngày giao mới nhất, hoặc nói rõ là không có; không được nói còn thiếu bản giải thích. |
| `investigator.py` (`guard_report`) | Bước dòng thời gian trích bản ghi lời hứa được ghi thêm người hứa, hạn và trạng thái. |
| `web/index.html` | Dòng ✓ nói rõ code chưa kiểm tra nguồn có chứng minh cho câu hay không. |
| `eval_investigation.py` | Sửa cách chấm sổ lời hứa khi một tin chứa hai lời hứa. |

## Kết quả đo

**Truy hồi** (không dùng model viết nên lặp lại được, 9 câu hỏi):

| | Trước | Sau |
|---|---|---|
| Tin bắt buộc lấy được | 94/102 | 98/102 |
| Bằng chứng then chốt | 61/69 | 65/69 |
| Tin không nên lấy mà vẫn lấy | 3 | 3 |
| Số tin trung bình mỗi câu | 35,7 | 37,2 |
| Tin duyệt của INV-002 (C2-148) | 2/3 lượt | 3/3 lượt |

**Báo cáo** (writer `gemini-3.5-flash-lite`, model chấm `gemini-3.8-flash`, 9 báo cáo mỗi lượt):

| Lượt (file trong `phase3_runs/`) | Đủ / một phần / thiếu (trên 45) | Kết luận cấm | Câu có bằng chứng | Then chốt được trích |
|---|---|---|---|---|
| `before_1` | 17 / 13 / 15 | 0 | 94% | 44/69 |
| `before_2` | 20 / 11 / 14 | 1 (và 1 nửa vời) | 97% | 45/69 |
| `middle` (ba quy tắc prompt, chưa ghi chú lời hứa) | 23 / 8 / 14 | 1 | 98% | 39/69 |
| `last_prompt` (prompt cuối, code cũ **thay** câu bằng bản ghi) | 14 / 14 / 17 | 0 | 98% | 42/69 |

- Sổ lời hứa đúng 36/39 ở mọi lượt. Thời gian trung bình 6,6–6,8 giây trước, 8,2–8,4 giây sau (tối đa 16,0).
- Hai lượt trước khi sửa đã lệch nhau 3 phát hiện. Không thể kết luận gì từ một lượt.
- **Code cuối (ghi thêm vào câu thay vì thay câu) chưa được chấm.**
- Hai quy tắc prompt đã thử và bỏ vì không có tác dụng: "bằng chứng loại trừ một nguyên nhân" và "mỗi bước ghi theo ngày của tin".

## Lỗi còn lại

Trong 3 báo cáo demo tạo bằng code cuối (chưa ai duyệt):

- **INV-001** (`f1848514`): tóm tắt nói không có ngày giao mới, nhưng bằng chứng có hạn 11/12 và chính mục việc cần làm cũng nhắc. Phải sửa tay hoặc tạo lại.
- **INV-003** (`87e8ac04`): viết "Mark did not delete the material". Bằng chứng chỉ cho phép nói không có gì cho thấy Mark đã xóa.
- **INV-003:** vài bước lặp ý vì ghi chú trạng thái nối sau câu đã nói cùng điều đó.
- **INV-002** (`4714890c`): không thấy lỗi khi đọc tay.

Qua các lượt đo:

- Chưa bao giờ nêu đủ: khách đã duyệt nội dung và khôi phục một phần (INV-003/001, phát hiện F5); test `curl` loại trừ lỗi code của mình (INV-002 F2).
- Thông báo của nhà cung cấp C2-061 (INV-002 F3) không bao giờ được truy hồi.

## Việc làm khi có quota

Hạn mức model chấm: khoảng 20 lần gọi/ngày mỗi model. Một lượt 9 báo cáo tốn 3 lần gọi chấm, nên 6 lượt (18 lần) vừa trong một ngày nếu quota còn nguyên.

**1. Đo code cuối, 3 lượt:**

```powershell
python eval_investigation.py --runs docs/phase3_runs/final_1.json
python eval_investigation.py --runs docs/phase3_runs/final_2.json
python eval_investigation.py --runs docs/phase3_runs/final_3.json
```

Lỗi giữa chừng (hết quota, giới hạn tốc độ): chạy lại đúng lệnh đó kèm `--resume`. Xem lại điểm không tốn quota: thêm `--rescore`.

**2. Đo không có câu prompt mới, 3 lượt:** trong `SYSTEM_PROMPT` của `investigator.py`, bỏ đoạn từ "When the complaint asks" đến "never say one is missing.", chạy như trên với tên `nosentence_1..3.json`.

**3. Quyết định:**

- Giữ câu prompt nếu trung bình số phát hiện đủ cao hơn bản không có nó ít nhất 3, và không tăng kết luận cấm. Ngược lại thì gỡ.
- Phase 3 đạt nếu trung bình bản giữ lại cao hơn mức trước khi sửa (18,5) ít nhất 3, không có kết luận cấm, và đọc tay 3 báo cáo chính thấy trả lời đúng câu khách hỏi, đúng ngày.
- 3 lượt chỉ phát hiện được chênh lệch lớn. Chênh dưới 3 coi như không phân biệt được.

**4. Đo hai model dự phòng** (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`): đặt `$env:INVESTIGATOR_MODEL` thành tên model, chạy với `--runs` riêng và `--resume` nhiều lần vì Groq miễn phí chỉ cho khoảng 1 báo cáo/phút hoặc chậm hơn. Xong thì `Remove-Item Env:INVESTIGATOR_MODEL`.

## Việc không cần quota

- Khởi động lại `python app.py` để nạp code mới.
- Duyệt 3 báo cáo demo mới, sửa hai lỗi ở trên.
- Commit Phase 3 (chờ đồng ý).

## Chưa làm, để bàn tiếp

- Phase 4: soạn thư trả lời khách từ báo cáo đã duyệt, không lộ thông tin nội bộ, người dùng sửa và xác nhận, app không tự gửi.
- Tài liệu và đóng gói (đã hoãn).

## Đo thêm ngày 2026-12-14: sửa prompt cho lỗi 1 và 2

Writer `gemini-3.5-flash-lite` (ép bằng `INVESTIGATOR_MODEL`), model chấm `gemini-3.8-flash`.

| Lượt | Đủ / một phần / thiếu | Kết luận cấm (kể cả ranh giới) |
|---|---|---|
| `final2_1.json` (9 báo cáo) | 20 / 9 / 16 (trên 45) | 0 |
| `final2_2.json` (9 báo cáo) | 19 / 14 / 12 (trên 45) | 1 |
| `final2_3.json` (mới chấm 3 báo cáo) | 7 / 6 / 2 (trên 15) | 0 |

Giữ câu chữ này: không thấy giảm so với `before_1`/`before_2`. Quy tắc đạt của Phase 3 (trung bình đủ ≥ 21,5 và không có kết luận cấm) **vẫn chưa đạt**.
`final_1`–`final_3` là bản câu chữ đầu, bị bỏ vì sinh thêm kết luận cấm; một số lượt còn lẫn model dự phòng.
