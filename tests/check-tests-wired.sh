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

# 夹具：根目录下只有 jstack 脚本和 tests/。
fixture() {
	rm -rf "$1"
	mkdir -p "$1/tests/nested"
	printf '#!/usr/bin/env bash\n' >"$1/jstack"
}
wire() { printf '%s\n' "$2" >>"$1/jstack"; }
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

[ "$fails" -eq 0 ]
