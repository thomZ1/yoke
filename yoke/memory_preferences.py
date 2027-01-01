"""Only complete, affirmative preference statements may cross workspaces."""

import re

_ZH_SCOPE = r"(?:所有|全部|跨)的?(?:项目|仓库)"
_EN_SCOPE = r"(?:(?:all|every) (?:projects?|repos?|repositories|repository)|across (?:projects|repos))"
_SCOPE = re.compile(rf"{_ZH_SCOPE}|\b{_EN_SCOPE}\b", re.I)
# A trailing exception can narrow even the preceding sentence or line.
_EXCEPTION = re.compile(
    rf"除了|除外|例外|(?:并非|而非|不是|不适用于) *{_ZH_SCOPE}|"
    r"(?:仅|只)(?:限|在|对|适用于)?(?:本|这个|当前)(?:项目|仓库)|"
    rf"\b(?:except|excluding|not {_EN_SCOPE}|only (?:for |in )?this (?:project|repo))\b",
    re.I,
)
_ZH = re.compile(
    rf"(?:请)?(?:我偏好|我喜欢)?(?:(?:记住|以后|今后)[，,]? *)?在?{_ZH_SCOPE}"
    r"(?:中|里|的)?(?:以后|今后)?(?:回答|回复|交接|输出)?(?:都|一律|始终)?(?:默认|统一)?"
    r"(?:请|要)?(?:使用|采用|改用|改成|换成|用|保持|偏好|喜欢)? *"
    r"(?:(?P<language>中文|英文|英语|汉语)|(?P<format>表格|列表|markdown|json)(?: *格式)?|"
    r"(?P<detail>简洁|简短|详细)(?:地|的)?) *(?:回答|回复|交接|输出|说明|解释)?",
    re.I | re.ASCII,
)
_EN_CONTEXT = rf"(?:across |in |for )?{_EN_SCOPE}"
_EN_VALUE = (
    r"(?:please )?(?:always |by default |from now on,? )?"
    r"(?:i prefer |use |switch to |reply in |answer in |be |keep (?:answers|replies) )"
    r"(?:(?P<language>english|chinese)|(?P<format>markdown|json|tables?|bullets?|bullet points)|"
    r"(?P<detail>concise|brief|detailed))(?: answers| replies| responses| handoffs)?"
)
_EN = [
    re.compile(pattern, re.I | re.ASCII)
    for pattern in (rf"{_EN_CONTEXT},? {_EN_VALUE}", rf"{_EN_VALUE} {_EN_CONTEXT}")
]


def scope_exception(text: str) -> bool:
    return bool(_EXCEPTION.search(text))


def shared_facet(text: str) -> str | None:
    """Validate the entire quote, including when reading an older personal store."""
    if not 3 <= len(text) <= 200 or not text.isprintable():
        return None
    if match := _ZH.fullmatch(text):
        if re.search(r"偏好|喜欢|用|换成|改成|要|保持|默认|统一|一律|始终|以后|今后", text):
            return match.lastgroup
    for pattern in _EN:
        if match := pattern.fullmatch(text):
            return match.lastgroup
    return None


# A comma can introduce a qualifier in either direction. Split only independently
# scoped project statements or a separate request to defer work.
_SEPARATE = re.compile(
    r"(?:本|这个|当前)?(?:项目|仓库)(?:以后|默认)?(?:部署|测试|构建|编译|发布|上线|分支|数据库)?"
    r"(?:默认)?(?:走|用|使用|采用|改用|是|为|到) *[a-z0-9_./-]+(?: run)?(?: test)?|"
    r"(?:部署|测试|构建|编译|发布|上线)留到下次|"
    r"this (?:project|repo) (?:uses|deploys to|builds with|tests with) [a-z0-9_./-]+",
    re.I | re.ASCII,
)


def shared_clauses(clauses: list[str]) -> dict[str, str | None]:
    """Distinguish project statements from rejected attempts at global scope."""
    scoped = {text: shared_facet(text) for text in clauses if _SCOPE.search(text)}
    if scoped and any(text and not (scoped.get(text) or _SEPARATE.fullmatch(text)) for text in clauses):
        return dict.fromkeys(scoped)
    return scoped
