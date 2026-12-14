-- ============================================================================
-- THE INVESTIGATOR (v2.1) - Upgraded 5-Stage Hybrid Retrieval CTE
-- Nâng cấp từ bản v2.0 để xử lý trọn vẹn bộ test v2 (chuỗi nhân quả 8-10 cấp,
-- mốc thời gian tham số hóa, và bảng lời hứa đầy đủ cả KEPT/BROKEN/DELAYED/PENDING).
--
-- Bind parameters:
--   $1 :: UUID         -- target project_id
--   $2 :: VECTOR      -- embedding của complaint_text, cùng model với cột e.embedding (investigator.retrieve đổi cột)
--   $3 :: TEXT[]       -- danh sách domain tags trích xuất từ complaint_text
--   $4 :: TIMESTAMPTZ  -- reference_date (ví dụ '2026-12-10T23:59:59Z'; NULL -> NOW())
-- ============================================================================

WITH RECURSIVE
-- STEP 1: Lọc nhiễu cứng & tính khoảng lặng (silence gap) trên dòng thời gian sạch
clean_timeline AS (
    SELECT
        e.id,
        e.project_id,
        e.occurred_at,
        e.source_channel,
        e.event_type,
        e.thread_ref,
        e.parent_event_id,
        e.tags,
        e.summary,
        e.raw_content,
        e.embedding,
        a.full_name AS actor_name,
        a.role      AS actor_role,
        LAG(e.occurred_at) OVER (ORDER BY e.occurred_at ASC) AS prev_occurred_at,
        LAG(a.role)        OVER (ORDER BY e.occurred_at ASC) AS prev_actor_role,
        LAG(e.summary)     OVER (ORDER BY e.occurred_at ASC) AS prev_summary,
        EXTRACT(EPOCH FROM (e.occurred_at - LAG(e.occurred_at) OVER (ORDER BY e.occurred_at ASC))) / 3600.0 AS gap_hours
    FROM events e
    LEFT JOIN actors a ON e.actor_id = a.id
    WHERE e.project_id = $1::UUID
      AND e.is_noise = FALSE
      -- as of the reference date: later messages do not exist yet
      AND e.occurred_at <= COALESCE($4::TIMESTAMPTZ, NOW())
),

-- STEP 2: Truy hồi lai, 2 slot độc lập (không dùng ngưỡng similarity)
-- Slot 2A: top-K theo cosine similarity
vector_hits AS (
    SELECT
        'EVIDENCE_MATCH'::TEXT AS finding_type,
        id AS event_id,
        occurred_at,
        source_channel,
        event_type,
        actor_name,
        actor_role,
        ROUND((1 - (embedding <=> $2::VECTOR))::NUMERIC, 3)::TEXT AS metric_detail,
        summary,
        raw_content,
        parent_event_id,
        thread_ref
    FROM clean_timeline
    WHERE embedding IS NOT NULL
    ORDER BY embedding <=> $2::VECTOR, occurred_at DESC
    LIMIT 15
),

-- Slot 2B: tag trùng hoặc event_type quan trọng, KHÔNG cạnh tranh chỗ với slot 2A
keyword_critical_hits AS (
    SELECT
        'KEYWORD_CRITICAL_MATCH'::TEXT AS finding_type,
        id AS event_id,
        occurred_at,
        source_channel,
        event_type,
        actor_name,
        actor_role,
        ROUND((1 - (embedding <=> $2::VECTOR))::NUMERIC, 3)::TEXT AS metric_detail,
        summary,
        raw_content,
        parent_event_id,
        thread_ref
    FROM clean_timeline
    WHERE (tags && $3::TEXT[] OR event_type IN ('BLOCKER', 'SCOPE_CHANGE', 'COMPLAINT'))
      AND id NOT IN (SELECT event_id FROM vector_hits)
    ORDER BY
        (event_type IN ('BLOCKER', 'SCOPE_CHANGE', 'COMPLAINT'))::INT
            + CARDINALITY(ARRAY(SELECT UNNEST(tags) INTERSECT SELECT UNNEST($3::TEXT[]))) DESC,
        embedding <=> $2::VECTOR,
        occurred_at DESC
    LIMIT 10
),

semantic_and_keyword_hits AS (
    SELECT * FROM vector_hits
    UNION ALL
    SELECT * FROM keyword_critical_hits
),

-- STEP 3A: Truy ngược chuỗi nhân quả ĐỆ QUY (hỗ trợ độ sâu 8-10+ cấp, chống lặp vòng)
causal_parents AS (
    -- Anchor: cha trực tiếp của các sự kiện trúng ở Step 2
    SELECT
        ct.id,
        ct.occurred_at,
        ct.source_channel,
        ct.event_type,
        ct.actor_name,
        ct.actor_role,
        ct.summary,
        ct.raw_content,
        ct.parent_event_id,
        ct.thread_ref,
        1 AS hop_depth,
        ARRAY[skh.event_id, ct.id] AS visited_ids
    FROM clean_timeline ct
    INNER JOIN semantic_and_keyword_hits skh ON ct.id = skh.parent_event_id

    UNION ALL

    -- Recursive step: leo tiếp lên sự kiện gốc đầu chuỗi (tối đa 10 cấp)
    SELECT
        parent.id,
        parent.occurred_at,
        parent.source_channel,
        parent.event_type,
        parent.actor_name,
        parent.actor_role,
        parent.summary,
        parent.raw_content,
        parent.parent_event_id,
        parent.thread_ref,
        cp.hop_depth + 1 AS hop_depth,
        cp.visited_ids || parent.id AS visited_ids
    FROM clean_timeline parent
    INNER JOIN causal_parents cp ON parent.id = cp.parent_event_id
    WHERE cp.hop_depth < 10
      AND NOT (parent.id = ANY(cp.visited_ids))
),

distinct_causal_parents AS (
    SELECT DISTINCT ON (id)
        'CAUSAL_ROOT_EVENT'::TEXT AS finding_type,
        id AS event_id,
        occurred_at,
        source_channel,
        event_type,
        actor_name,
        actor_role,
        ('Causal hop ' || hop_depth)::TEXT AS metric_detail,
        summary,
        raw_content,
        parent_event_id,
        thread_ref
    FROM causal_parents
    WHERE id NOT IN (SELECT event_id FROM semantic_and_keyword_hits)
    ORDER BY id, hop_depth ASC
),

-- STEP 3B: Kéo thêm 1-hop Con trực tiếp của các sự kiện trúng ở Step 2
causal_children AS (
    SELECT DISTINCT ON (ct.id)
        'CAUSAL_CHILD_EVENT'::TEXT AS finding_type,
        ct.id AS event_id,
        ct.occurred_at,
        ct.source_channel,
        ct.event_type,
        ct.actor_name,
        ct.actor_role,
        'Causal child 1-hop'::TEXT AS metric_detail,
        ct.summary,
        ct.raw_content,
        ct.parent_event_id,
        ct.thread_ref
    FROM clean_timeline ct
    WHERE ct.parent_event_id IN (SELECT event_id FROM semantic_and_keyword_hits)
      AND ct.id NOT IN (SELECT event_id FROM semantic_and_keyword_hits)
      AND ct.id NOT IN (SELECT event_id FROM distinct_causal_parents)
    ORDER BY ct.id, ct.occurred_at ASC
),

-- STEP 4: Phát hiện khoảng lặng bất thường (>48h sau tin nhắn CLIENT hoặc >72h ngưng trệ)
silence_gaps_48h AS (
    SELECT
        'SILENCE_GAP_48H'::TEXT AS finding_type,
        id AS event_id,
        occurred_at,
        source_channel,
        'SILENCE_ALERT'::VARCHAR(50) AS event_type,
        actor_name,
        actor_role,
        ('Silent gap of ' || ROUND(gap_hours::NUMERIC, 1) || 'h since ' || TO_CHAR(prev_occurred_at, 'YYYY-MM-DD HH24:MI'))::TEXT AS metric_detail,
        ('Unusual ' || ROUND(gap_hours::NUMERIC, 1) || 'h silence following: "' || prev_summary || '"')::TEXT AS summary,
        raw_content,
        parent_event_id,
        thread_ref
    FROM clean_timeline
    WHERE gap_hours > 48.0
      AND (prev_actor_role = 'CLIENT' OR gap_hours > 72.0)
),

-- STEP 5: Lấy đầy đủ Commitments (Giữ/Vỡ/Trễ/Quá hạn) theo mốc reference_date tham số hóa
commitments_as_of AS (
    SELECT
        c.id, c.project_id, c.source_event_id, c.promised_by, c.description, c.due_date,
        CASE
            -- proven by a message dated after the reference date: not known yet
            WHEN r.occurred_at > COALESCE($4::TIMESTAMPTZ, NOW()) THEN 'PENDING'
            -- BROKEN with no proving message means a missed deadline, so the deadline must have passed
            WHEN c.status = 'BROKEN' AND r.id IS NULL AND c.due_date > COALESCE($4::TIMESTAMPTZ, NOW()) THEN 'PENDING'
            -- shortcut: KEPT/DELAYED with no proving message cannot be dated; ingestion and seed never write one
            ELSE c.status
        END::VARCHAR(30) AS status
    FROM commitments c
    LEFT JOIN events r ON r.id = c.resolution_event_id
    WHERE c.project_id = $1::UUID
),

project_commitments AS (
    SELECT
        CASE
            WHEN c.status IN ('BROKEN', 'DELAYED') THEN 'BROKEN_OR_DELAYED_COMMITMENT'
            WHEN c.status = 'PENDING' AND c.due_date < COALESCE($4::TIMESTAMPTZ, NOW()) THEN 'OVERDUE_COMMITMENT'
            WHEN c.status = 'KEPT' THEN 'KEPT_COMMITMENT'
            ELSE 'ACTIVE_COMMITMENT'
        END AS finding_type,
        c.source_event_id AS event_id,
        COALESCE(c.due_date, e.occurred_at) AS occurred_at,
        'COMMITMENT_TRACKER'::VARCHAR(30) AS source_channel,
        c.status AS event_type,
        a.full_name AS actor_name,
        a.role      AS actor_role,
        (
            'Due: ' || COALESCE(TO_CHAR(c.due_date, 'YYYY-MM-DD'), 'N/A') ||
            CASE
                WHEN c.status = 'PENDING' AND c.due_date < COALESCE($4::TIMESTAMPTZ, NOW())
                THEN ' (OVERDUE vs ref date)'
                ELSE ''
            END
        )::TEXT AS metric_detail,
        ('Commitment (' || c.status || '): ' || c.description)::TEXT AS summary,
        e.raw_content,
        e.parent_event_id,
        e.thread_ref
    FROM commitments_as_of c
    JOIN events e ON c.source_event_id = e.id
    LEFT JOIN actors a ON c.promised_by = a.id
    WHERE e.occurred_at <= COALESCE($4::TIMESTAMPTZ, NOW())
      AND c.status IN ('BROKEN', 'DELAYED', 'KEPT', 'PENDING')
),

-- STEP 6: replies to anything already retrieved, so a question is not shown without its answer
--         (e.g. a request found as a child, and the approval that replies to it)
found AS (
    SELECT event_id FROM semantic_and_keyword_hits
    UNION SELECT event_id FROM distinct_causal_parents
    UNION SELECT event_id FROM causal_children
    UNION SELECT event_id FROM silence_gaps_48h
    UNION SELECT event_id FROM project_commitments
),

follow_up_replies AS (
    SELECT
        'CAUSAL_CHILD_EVENT'::TEXT AS finding_type,
        ct.id AS event_id,
        ct.occurred_at,
        ct.source_channel,
        ct.event_type,
        ct.actor_name,
        ct.actor_role,
        'Reply to a retrieved message'::TEXT AS metric_detail,
        ct.summary,
        ct.raw_content,
        ct.parent_event_id,
        ct.thread_ref
    FROM clean_timeline ct
    WHERE ct.parent_event_id IN (SELECT event_id FROM found)
      AND ct.id NOT IN (SELECT event_id FROM found)
)

-- FINAL OUTPUT: Hợp nhất ngữ cảnh theo trình tự thời gian để đưa vào Investigator Agent
SELECT * FROM (
    SELECT * FROM semantic_and_keyword_hits
    UNION ALL
    SELECT * FROM distinct_causal_parents
    UNION ALL
    SELECT * FROM causal_children
    UNION ALL
    SELECT * FROM silence_gaps_48h
    UNION ALL
    SELECT * FROM project_commitments
    UNION ALL
    SELECT * FROM follow_up_replies
) unified_investigation_context
ORDER BY occurred_at ASC, finding_type;