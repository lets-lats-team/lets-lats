-- 첫 분석이 찾은 입력 제안(A04 suggestedInputs, D-060). 층 수 후보는 PR 11, 공사 방식 제안은 PR 13A가 같은 칸에 넣는다
ALTER TABLE analysis ADD COLUMN suggested_inputs_json jsonb;
