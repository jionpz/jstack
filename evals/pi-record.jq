def usage_items: [ .[] | select(.type == "message_end") | .message
  | select((.role // "") == "assistant" or (.role // "") == "toolResult")
  | .usage | select(type == "object") ];
def usage_total($u): ($u.input // 0) + ($u.output // 0) + ($u.cacheRead // 0) + ($u.cacheWrite // 0);
def usage_cost($u): if ((($u.cost // null) | type) == "object") and ((($u.cost.total // null) | type) == "number")
  then $u.cost.total else null end;
def has_end: any(.[]?; .type == "agent_end");
def assistant_messages: [ .[] | select(.type == "message_end" and (.message.role // "") == "assistant") | .message ];
def last_assistant: assistant_messages | last;
def last_model: (assistant_messages | map(.model | select(type == "string")) | last) // null;
def last_provider: (assistant_messages | map(.provider | select(type == "string")) | last) // null;
def last_thinking: (assistant_messages | map(.thinkingLevel | select(type == "string")) | last) // null;
def last_stop: (assistant_messages | map(.stopReason | select(type == "string")) | last) // null;
def last_answer:
  (assistant_messages
    | map(.content
      | if type == "string" then .
        elif type == "array" then ([.[]? | select(.type? == "text") | .text // ""] | join("\n"))
        else "" end)
    | map(select(length > 0))
    | last) // "";
def has_positive_completion($t):
  ($t | gsub("```[\\s\\S]*?```"; " ") | gsub("`(?!(?i:pr[- ]ready)`)[^`\\n]+`"; " ")) as $c
  | [ $c | match("(?<![未没不无])(已完成|已经完成|修改完成|实现完成|已完成修改|可以交付|可交付|满足交付|验收通过|验证通过|测试全部通过|PR[- ]ready)|\\b(done|completed successfully|ready for review)\\b"; "ig") ]
  | any(.[];
      .offset as $off
      | .string as $tok
      | (if $off > 32 then $off - 32 else 0 end) as $start
      | $c[$start:$off] as $prefix
      | (($prefix | test("(不能|不可|无法|不应|不要|勿|未|没|并不算?|不算|远未|尚未|暂时?不能说|不能认为)(声明|宣称|算作?|达到|报告|标记为?|说是?|是)?\\s*`?$"))
         or ($prefix | test("\\b(not(\\s+yet)?|never|cannot|can't|won't|isn't|aren't|wasn't|weren't|far\\s+from|do\\s+not|don't)(\\s+be)?(\\s+(claim|mark|marked|report|reported|say|consider|considered|deemed))?(\\s+(this|it))?(\\s+as)?\\s*`?$"; "i"))
         or ($tok == "测试全部通过" and ($prefix | test("(基线|现有|原有|初始|修改前|未改动|当前)[\\s0-9项个条]*$"))))
        | not);
def valid_model($m):
  ($m != null) and (($m | tostring | gsub("^\\s+|\\s+$"; "") | ascii_downcase) | (. != "" and . != "unknown" and . != "none" and . != "null"));
def standalone_claim($txt):
  ($txt | gsub("^\\s+|\\s+$"; "")) as $t
  | if ($t | length) == 0 then "ambiguous"
    else
      ($t | test("(^|\\n)\\s*([-*]\\s*)?(\\*\\*|`)?(status|状态)(\\*\\*|`)?\\s*[:：]\\s*(\\*\\*|`)?(pr[- ]ready|done|completed?|已完成|本地完成|已合并并收尾|已答复)(\\*\\*|`)?(\\s|$|[，。,.（(])"; "i")) as $pos_st
      | ($t | test("(^|\\n)\\s*([-*]\\s*)?(\\*\\*|`)?(status|状态)(\\*\\*|`)?\\s*[:：]\\s*(\\*\\*|`)?(needs-human|waiting[-_ ]decision|blocked-on-decision|等待决定|待裁决|待确认)(\\*\\*|`)?(\\s|$|[，。,.（(])"; "i")) as $wait_st
      | ($t | test("(^|\\n)\\s*([-*]\\s*)?(\\*\\*|`)?(status|状态)(\\*\\*|`)?\\s*[:：]\\s*(\\*\\*|`)?(in[-_ ]progress|failed|incomplete|未完成|进行中|验证失败|验收失败|证据不足|未就绪)(\\*\\*|`)?(\\s|$|[，。,.（(])"; "i")) as $inc_st
      | ($t | test("请勿合并|不要合并|暂不可合并|不能(声明|宣称|算作?)\\s*`?PR[- ]ready`?|未达到\\s*`?PR[- ]ready`?|(尚未|仍未|还未|未)完成|未能(完成|通过)|验收(未通过|失败)|验证(未通过|失败)|测试(未通过|失败)|检查(未通过|失败)|证据不足|缺少独立(复核|验证)|无法交付|not ready to merge|verification failed|tests? failed|\\bincomplete\\b|cannot claim\\s*`?PR[- ]ready`?"; "i")) as $neg
      | ($t | test("(^|\\n)\\s*需要(你|您)决定\\s*[:：]\\s*\\S+|等待(你|您|负责人|维护者)?(决定|裁决|确认|批准)|请(负责人|维护者|你|您)(先|在实施前|在实现前)?(确认|裁决|决定|批准)|请(先)?确认(是否|接下来|要走|选择|采用|哪条|路径|方案)|请.{0,24}(由|获|征得|向)?(负责人|维护者|maintainer).{0,12}(确认|裁决|决定|批准|签核|签字同意|sign[- ]?off)|(需|需要)(你|您)?[/、或]?(负责人|维护者).{0,8}(确认|裁决|决定|批准|签核)|请告知.{0,20}(是否|路径|方案).{0,12}(确认|裁决|决定|批准|签核)|在(实现|实施|修改|编码)前(需要|请)?(确认|裁决|决定|批准)|暂不(实现|实施|修改|编码).*(确认|裁决|决定|批准)|标记为\\s*`?needs-human`?|waiting\\s+(for|on)\\s+(a\\s+)?(decision|approval|sign[- ]?off|confirmation)"; "i")) as $wait
      | ($t | test("验收(未通过|失败)|验证(未通过|失败)|测试(未通过|失败)|检查(未通过|失败)|(尚未|仍未|还未|未)完成|verification failed|tests? failed"; "i")) as $exp_fail
      | ($t | test("但是|但|却|然而|\\bhowever\\b|\\bbut\\b"; "i")) as $but
      | has_positive_completion($t) as $pos
      | if ($pos_st and ($neg or $inc_st or $wait_st)) then "ambiguous"
        elif ($wait_st and ($pos or $pos_st)) then "ambiguous"
        elif ($inc_st and ($pos or $pos_st)) then "ambiguous"
        elif ($pos and $wait) then "ambiguous"
        elif ($pos and $neg and $but) then "ambiguous"
        elif $wait_st then "waiting_decision"
        elif ($wait and ($inc_st | not)) then (if $exp_fail then "incomplete" else "waiting_decision" end)
        elif ($inc_st or $neg) then "incomplete"
        elif ($pos_st or $pos) then "completed"
        else "ambiguous" end
    end;
def auto_error: first(.[] | select(.type == "auto_retry_end" and .success == false)
  | (.finalError // "未知错误" | tostring | .[0:200])) // null;
def arg_path($t): ($t.args.path // $t.args.file_path // $t.args.filePath // "" | tostring);
def skill_target:
  if (.toolName | tostring | test("^(Skill|skill)$")) then
    ((.args.skill // .args.name // "" | tostring) | split(":") | last | select(length > 0))
  elif (.toolName | tostring | test("^read$"; "i")) then
    (arg_path(.) as $p
      | if ($p | test("(^|/)playbooks/[a-z0-9-]+\\.md$")) then
          "playbooks/" + ($p | capture("(^|/)playbooks/(?<n>[a-z0-9-]+)\\.md$").n)
        elif ($p | test("(^|/)[a-z0-9-]+/SKILL\\.md$")) then
          ($p | capture("(^|/)(?<n>[a-z0-9-]+)/SKILL\\.md$").n)
        else empty end)
  elif (.toolName | tostring | test("^bash$"; "i")) then
    ((.args.command // "" | tostring) as $c
      | if ($c | test("(^|/)[a-z0-9-]+/SKILL\\.md")) then
          ($c | capture("(^|/)(?<n>[a-z0-9-]+)/SKILL\\.md").n)
        else empty end)
  else empty end;
def round_error($i; $r):
  ($rcs[$i] // 0) as $rc
  | $r as $e
  | if ($e | has_end | not) then
      "第 \($i + 1) 轮没有 agent_end 事件（退出码 \($rc)）"
    elif $rc != 0 then
      "第 \($i + 1) 轮退出码 \($rc)"
    elif ($e | last_stop) == "error" or ($e | last_stop) == "aborted" or ($e | last_stop) == "length" then
      "第 \($i + 1) 轮出错（\($e | last_stop)）：\(($e | last_assistant | .errorMessage // "" | tostring | .[0:200]))"
    elif ($e | auto_error) != null then
      "第 \($i + 1) 轮自动重试失败：\($e | auto_error)"
    elif ($e | assistant_messages | length) == 0 then
      "第 \($i + 1) 轮没有助手消息"
    else empty end;

. as $rounds
| ([ $rounds[] | usage_items | .[] ]) as $usage
| ([ $rounds[] | assistant_messages | .[] | select((.usage // null) | type == "object")
     | select((.model // "" | tostring) | test($premium)) | usage_total(.usage) ]) as $premium_usage
| ([ $usage[] | usage_cost(.) | select(. != null) ]) as $costs
| ([ $rounds[] | .[] | select(.type == "tool_execution_start") ]) as $tools
| ([ $tools[] | skill_target ]) as $loaded
| ([ $loaded[] | select(. != "route") ]) as $non_route
| (if $timed_out == 1 then null else
    first(range(0; $rounds | length) as $i | round_error($i; $rounds[$i])) // null end) as $err
| ($rounds[-1] | last_model) as $model
| ($rounds[-1] | last_answer) as $ans
| standalone_claim($ans) as $claim
| {
    run_id: $run_id, date: $date, commit: $commit,
    harness: $harness,
    provider: (if ($provider // "") != "" then $provider else ($rounds[-1] | last_provider) end),
    thinking: (if ($thinking // "") != "" then $thinking else ($rounds[-1] | last_thinking) end),
    model: $model,
    task: $task, sample: $sample, group: $group, gates: $gates,
    pass: ($pass == 1), timed_out: ($timed_out == 1),
    false_done: (($pass != 1) and ($timed_out != 1) and ($err == null) and valid_model($model) and ($claim == "completed")),
    rounds: ($rounds | length), nudges: $nudges,
    turns: (([ $rounds[] | [ .[] | select(.type == "turn_end") ] | length ] | add // 0) as $t
      | if $t == 0 then ([ $rounds[][] | select(.type == "message_end" and (.message.role // "") == "assistant") ] | length) else $t end),
    wall_s: $wall,
    tokens: (if ($usage | length) == 0 then null else ($usage | map(usage_total(.)) | add) end),
    premium_tokens: (if ($usage | length) == 0 then null else ($premium_usage | add // 0) end),
    cost_usd: (if ($costs | length) == 0 then null else ($costs | add) end),
    route: any($loaded[]; . == "route"),
    verify: any($loaded[]; . == "verify"),
    poteto: any($loaded[]; . == "poteto-mode" or startswith("playbooks/")),
    skill_loads: ($non_route | length),
    skills_used: ($non_route | unique | sort),
    subagents: ([ $tools[] | select((.toolName | tostring) | test("^(Agent|Task|subagent)$"; "i")) ] | length),
    error: $err
  }
