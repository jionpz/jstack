#!/usr/bin/env bash
# check 自身的守卫：tests/ 下的测试文件（含子目录）必须在 jstack 脚本的非注释行里按路径引用，否则 check 失败（#136）。
# 只把 check_tests_wired 从 jstack 里取出来在临时目录上跑，不跑整个 check。
set -u
REPO=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
fails=0

t() {
	local name=$1
	shift
	if "$@" >/dev/null 2>&1; then echo "✓ $name"; else echo "✗ $name"; fails=$((fails + 1)); fi
}
not() { ! "$@"; }
say() { printf '%s\n' "$*"; }
eval "$(sed -n '/^check_tests_wired() {$/,/^}$/p' "$REPO/jstack")"
prints_ok() { [ "$(check_tests_wired)" = "✓ tests/ 下的测试文件全部接入 ./jstack check" ]; }
names_missing() {
	local out
	out=$(check_tests_wired 2>&1)
	case $out in *"tests/nested/b.py 没有被 ./jstack check 执行"*) return 0 ;; esac
	return 1
}

# 夹具：根目录下只有 jstack 脚本和 tests/。脚本只有一个空的 cmd_check 函数，接线行都写进它的函数体。
fixture() {
	rm -rf "$1"
	mkdir -p "$1/tests/nested"
	printf '#!/usr/bin/env bash\ncmd_check() {\n}\n' >"$1/jstack"
}
# 把一行写进 cmd_check 的函数体（也就是最后一个 } 之前）。
wire() {
	{ sed '$d' "$1/jstack"; printf '%s\n' "$2"; tail -n 1 "$1/jstack"; } >"$1/jstack.new" &&
		mv "$1/jstack.new" "$1/jstack"
}
# 把一行写在 cmd_check 之前，也就是函数体之外。
wire_outside() { { printf '%s\n' "$2"; cat "$1/jstack"; } >"$1/jstack.new" && mv "$1/jstack.new" "$1/jstack"; }
mkfile() { mkdir -p "$(dirname "$1")"; printf '# test\n' >"$1"; }


F="$T/all-wired"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" 'python3 -I "$ROOT/tests/nested/b.py"'
ROOT=$F
t "全部按路径接入时通过" check_tests_wired
t "通过时打印一行 ✓" prints_ok

F="$T/comment-only"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" '# 以后接入 python3 -I "$ROOT/tests/nested/b.py"'
ROOT=$F
t "只在注释里提到的测试算未接入" not check_tests_wired
t "失败时点名子目录里的文件" names_missing

F="$T/basename-only"
fixture "$F"
mkfile "$F/tests/nested/b.py"
wire "$F" 'python3 -I "$ROOT/tests/b.py"'
ROOT=$F
t "只写文件名不写子目录路径算未接入" not check_tests_wired

F="$T/trailing-comment"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh" # 以后接 python3 -I "$ROOT/tests/nested/b.py"'
ROOT=$F
t "行尾注释里提到的不算接入" not check_tests_wired
t "行尾注释时点名那个文件" names_missing

F="$T/noop"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" ': "$ROOT/tests/nested/b.py"'
ROOT=$F
t "以 : 开头的空操作行不算接入" not check_tests_wired

F="$T/suffix"
fixture "$F"
mkfile "$F/tests/a.sh"
wire "$F" 'bash "$ROOT/tests/a.sh.bak"'
ROOT=$F
t "更长的路径（a.sh.bak）不算引用了 a.sh" not check_tests_wired

F="$T/outside-function"
fixture "$F"
mkfile "$F/tests/a.sh"
wire_outside "$F" 'bash "$ROOT/tests/a.sh"'
ROOT=$F
t "只在 cmd_check 之外引用的不算接入" not check_tests_wired

F="$T/print-only"
fixture "$F"
mkfile "$F/tests/a.sh"
wire "$F" 'bash "$ROOT/tests/a.sh"'
mkfile "$F/tests/nested/b.py"
wire "$F" 'echo "$ROOT/tests/nested/b.py"'
ROOT=$F
t "只 echo 路径不会执行，不算接入" not check_tests_wired
t "只 echo 路径时点名那个文件" names_missing

F="$T/wrapped-print"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
mkfile "$F/tests/nested/c.py"
mkfile "$F/tests/nested/d.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" 'command echo "$ROOT/tests/nested/b.py"'
wire "$F" 'test -f "$ROOT/tests/nested/c.py"'
wire "$F" '/bin/cat "$ROOT/tests/nested/d.py"'
ROOT=$F
t "打印、判断路径的行不算接入" not check_tests_wired
t "被包装的打印也点名文件" names_missing

F="$T/interpreter-lookalike"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
mkfile "$F/tests/nested/c.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" 'notbash "$ROOT/tests/nested/b.py"'
wire "$F" 'command node-gyp "$ROOT/tests/nested/c.py"'
ROOT=$F
t "名字里含 bash 或 node 的命令不算解释器" not check_tests_wired
t "名字近似的命令也点名文件" names_missing

F="$T/semicolon"
fixture "$F"
mkfile "$F/tests/a.sh"
wire "$F" 'if bash "$ROOT/tests/a.sh"; then :; fi'
ROOT=$F
t "路径后紧跟分号也算接入" check_tests_wired

F="$T/relative-path"
fixture "$F"
mkfile "$F/tests/a.sh"
wire "$F" 'bash tests/a.sh'
ROOT=$F
t "只写相对路径不算接入" not check_tests_wired

F="$T/path-with-space"
fixture "$F"
mkdir -p "$F/tests/sub dir"
mkfile "$F/tests/sub dir/a.sh"
wire "$F" 'if command bash "$ROOT/tests/sub dir/a.sh"; then :; fi'
ROOT=$F
t "带空格的路径按完整路径接入" check_tests_wired

F="$T/lookalike-python"
fixture "$F"
mkfile "$F/tests/a.sh"
wire "$F" 'python3-not-an-interpreter "$ROOT/tests/a.sh"'
ROOT=$F
t "名字里带连字符的 python 变体不算解释器" not check_tests_wired

F="$T/prefix-path"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'command bash "prefix$ROOT/tests/nested/b.py"'
ROOT=$F
t "路径前面还粘着别的字符不算接入" not check_tests_wired
t "前缀粘连也点名文件" names_missing

F="$T/hash-in-name"
fixture "$F"
mkfile "$F/tests/valid # name.py"
wire "$F" 'command python3 "$ROOT/tests/valid # name.py"'
ROOT=$F
t "文件名里的 # 不被当成注释" check_tests_wired

F="$T/at-suffix"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'command bash "$ROOT/tests/nested/b.py@backup"'
ROOT=$F
t "路径后面粘着 @ 后缀不算接入" not check_tests_wired
t "带 @ 后缀时也点名文件" names_missing

F="$T/comment-after-semicolon"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh";# "$ROOT/tests/nested/b.py"'
ROOT=$F
t "分号后的 # 是注释，里面的路径不算接入" not check_tests_wired
t "分号注释也点名文件" names_missing

F="$T/plus-suffix"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'command bash "$ROOT/tests/nested/b.py+backup"'
ROOT=$F
t "路径后面粘着 + 后缀不算接入" not check_tests_wired
t "带 + 后缀时也点名文件" names_missing

F="$T/nested-function"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" 'helper() {'
wire "$F" 'python3 -I "$ROOT/tests/nested/b.py"'
wire "$F" '}'
ROOT=$F
t "嵌套函数里的引用不算接入" not check_tests_wired
t "嵌套函数也点名文件" names_missing

F="$T/hash-suffix"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'command bash "$ROOT/tests/nested/b.py#old"'
ROOT=$F
t "路径后面粘着 #old 不算接入" not check_tests_wired
t "带 #old 后缀时也点名文件" names_missing

F="$T/python-extra"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'python3.12extra "$ROOT/tests/nested/b.py"'
ROOT=$F
t "python3.12extra 不是解释器" not check_tests_wired
t "解释器名带尾巴时也点名文件" names_missing

F="$T/function-form"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" 'function unused {'
wire "$F" 'python3 -I "$ROOT/tests/nested/b.py"'
wire "$F" '}'
ROOT=$F
t "function 形式定义的嵌套函数也不算接入" not check_tests_wired
t "function 形式也点名文件" names_missing

F="$T/def-with-comment"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" 'unused() { # helper'
wire "$F" 'python3 -I "$ROOT/tests/nested/b.py"'
wire "$F" '}'
ROOT=$F
t "函数定义行带注释仍然识别为嵌套函数" not check_tests_wired
t "带注释的嵌套函数也点名文件" names_missing

F="$T/nested-block"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
wire "$F" 'bash "$ROOT/tests/a.sh"'
wire "$F" 'helper() {'
wire "$F" 'if true; then'
wire "$F" 'python3 -I "$ROOT/tests/nested/b.py"'
wire "$F" 'fi'
wire "$F" '}'
ROOT=$F
t "嵌套函数里的代码块不提前结束函数体" not check_tests_wired
t "嵌套代码块也点名文件" names_missing

F="$T/legal-name-chars"
fixture "$F"
mkfile "$F/tests/a.sh"
mkfile "$F/tests/nested/b.py"
for suffix in '~' ',' ':' '%'; do
	rm -rf "$F"
	fixture "$F"
	mkfile "$F/tests/a.sh"
	mkfile "$F/tests/nested/b.py"
	wire "$F" "command bash \"\$ROOT/tests/nested/b.py$suffix\""
	ROOT=$F
	t "路径后面粘着 $suffix 不算接入" not check_tests_wired
done

F="$T/real-tree"
ROOT=$REPO
t "真实仓库的测试文件全部接入" check_tests_wired

[ "$fails" -eq 0 ]
