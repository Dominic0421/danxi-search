# 旦夕检索 · danxi-search

用一句话搜索复旦旦夕树洞和蛋壳课评。可以交给 Codex 汇总，也可以在 Windows 终端直接获取 JSON。

> `$danxi-search` 查一下马原有哪些老师口碑比较好。分开说讲课、作业量和考核，标明哪些评价来自不同学期。

**[下载 Windows 分享版](https://github.com/Dominic0421/danxi-search/releases/latest/download/danxi-search-windows.zip)** · [技能说明](SKILL.md) · [命令行源码](scripts/danxi.py)

这是一个非官方只读工具，需使用自己的旦夕论坛账号。无需安装旦夕桌面版或第三方 Python 包。

## 开始使用

准备好 Windows、带 Tcl/Tk 的 Python 3.10 或更新版本，以及能访问旦夕的网络。只用命令行时无需安装 Codex。

1. 下载上面的 ZIP，解压得到 `danxi-search` 文件夹。
2. 把整个文件夹放进 `%USERPROFILE%\.codex\skills\`。如果自定义了 `CODEX_HOME`，放进它的 `skills` 目录。确保 `danxi-search\SKILL.md` 存在，避免多套一层目录。
3. 在 Codex 中打开新对话，输入下面这句话。如果找不到技能，重启 Codex 后重试。

> 用 `$danxi-search` 打开本机登录窗口，登录后验证树洞和课评连接，只显示验证结果。

在弹出的本机窗口里输入**旦夕论坛邮箱和论坛密码**。请勿输入学校 UIS 或邮箱服务的密码，也不要把密码或令牌发到聊天里。

## 可以怎么问

| 目的 | 示例 |
| --- | --- |
| 找标签 | `$danxi-search` 列出名称包含“选课”的标签，按热度排序。 |
| 查老师 | `$danxi-search` 查张小明老师的马原，看看树洞里怎么评价他的讲课和作业量。 |
| 组合筛选 | `$danxi-search` 在“选课”标签下搜“马原”，排除“求课”和“换课”。 |
| 比较课评 | `$danxi-search` 比较高等数学各班的作业量和小测频率，标出样本较少的老师。 |
| 管理偏好 | `$danxi-search` 把“二手书”加入常用屏蔽词，把“交易”加入常用屏蔽标签。 |
| 回查来源 | `$danxi-search` 给出支持刚才结论的简短摘录、学期和可回查的编号。 |

**屏蔽词**只过滤命中的单条主楼、回复或课评。**屏蔽标签**会排除整条树洞及其回复。临时过滤只对本次查询生效，明确要求长期保存时才会写入本机列表。

## 在 PowerShell 中使用

进入解压后的 `danxi-search` 文件夹，运行以下命令。如果电脑只有 `python` 命令，可用它替换 `py`。

```powershell
$cli = '.\scripts\danxi.py'
py -X utf8 $cli login
py -X utf8 $cli verify
```

`verify` 在树洞和课评各尝试检索一条，只显示统计或错误。检索命令默认也只显示统计，添加 `--details` 才会输出命中内容。

```powershell
# 按名称查标签，再按完整标签名筛帖
py -X utf8 $cli tags -q '选课' --limit 10
py -X utf8 $cli tree --tag '选课' -i '马原' -x '求课' --exclude-tag '交易' --details

# 任一关键词命中即可
py -X utf8 $cli tree -i '高数' -i '高等数学' --match any --details

# 姓名为示例。兼搜张小明和 zxm，同时要求包含“马原”或“马基”
py -X utf8 $cli tree --name '张小明' -i '马原' -i '马基' --match any --details

# 只知道缩写时，可以直接查缩写
py -X utf8 $cli tree --initials 'ZXM' -i '马原' --details

# 先定位课程，再筛选评价的标题和正文
py -X utf8 $cli reviews --course '高等数学' -i '作业' --limit 10 --details

# 查看或修改本机偏好
py -X utf8 $cli block list
py -X utf8 $cli block-tag list
py -X utf8 $cli block-tag add '交易'
py -X utf8 $cli block-tag remove '交易'
```

## 如何理解结果

**人名检索**会合并全名与首字母的搜索结果，按楼层编号去重。`name_matches` 分开统计全名和仅缩写命中。多人可能共用缩写，请结合课名和帖子上下文核对。蛋壳课评中的 `--teacher` 仍使用完整姓名。

首字母由 Windows 自带的 ICU 推断。遇到多音字，可用 `--name '单明' --initials sm` 手动指定，多个候选可重复写 `--initials`。系统无法推断时，程序会提示并保留全名检索。

- **树洞**只指定标签时浏览近期主楼。有搜索词时检索主楼和回复，再核对所属帖子的标签。多个关键词默认须在同一条内容中全部命中。多个标签默认也要全部命中，可分别用 `--match any` 和 `--tag-match any` 切换。
- **课评**需要课程名、课程代码或教师姓名。用 `--course` 定位课程，用 `--teacher` 限定教师，支持同时使用。无法直接跨全库搜索评语。
- **范围**默认每个来源最多返回 20 条。若 `bounded` 为 `true`，表示达到了结果或扫描上限。可按需调整 `--limit`、`--pages` 或课评的 `--groups`。零命中只代表本次范围内没有匹配。不同学期的考核安排可能变化。

## 登录、隐私与排查

- 登录信息提交至 `auth.fduhole.com`，脚本将令牌存入 Windows 凭据管理器，不保存论坛密码。运行 `py -X utf8 $cli logout` 可清除这个工具的本机登录令牌。
- 常用屏蔽词和标签分别保存在 `%LOCALAPPDATA%\danxi-search\blocked.json` 与 `blocked-tags.json`。分享安装包时不需要附带这些文件。
- 使用 Codex 汇总时，命中内容会进入模型上下文。若只想在本机查看，可直接运行命令行。请勿把个人信息、令牌、私密帖子或原始检索结果发到公开 Issue。
- 连接超时时，先确认校园网或校园 VPN 可用，再运行 `py -X utf8 $cli check`。也可用 `py -X utf8 $cli --system-proxy check` 对比系统代理。HTTP 响应只说明服务可达，实际检索请用 `verify` 检查。

更多选项见 `py -X utf8 $cli tree --help` 和 `py -X utf8 $cli reviews --help`。接口行为以旦夕服务为准。相关项目见 [旦夕开发组的 DanXi 客户端](https://github.com/DanXi-Dev/DanXi)。

## 贡献者 · Contributors

- [@Dominic0421](https://github.com/Dominic0421) 发起项目，设计检索与屏蔽规则，参与实测并维护仓库。
- [@codex](https://github.com/codex)（OpenAI 编程助手）协助实现命令行工具和 Codex 技能，编写测试与使用文档。
