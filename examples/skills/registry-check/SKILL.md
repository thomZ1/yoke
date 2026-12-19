---
name: registry-check
description: 仅通过本地项目文件与 inventory 查询项目名和库存登记版本。涉及发布草稿或官方版本时改用 release-check。
---
调用 read_file 读取 project.json。用其中的 project 字段调用 inventory 的 get_version。
只报告文件中的项目名与库存返回的版本号。缺少数据时说明原因。
