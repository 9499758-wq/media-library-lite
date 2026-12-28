# media-library-lite

嫌现成图库太重，自己写了一个：单文件 Python，只用标准库 + ffmpeg 做缩略图，内存占用约 24MB。

## 功能
- 图片/视频上传、拖拽多选、进度显示，单文件最大 8GB
- 16MB 分片上传 + 断点续传，中断只补缺片，哈希校验
- 原文件不压缩，Range 播放视频
- ffmpeg 生成缩略图，自动分类归档
- 账号权限：管理员/员工，PBKDF2 存密码，登录失败锁定，CSRF 防护
- 上传魔数校验，伪装文件拒绝；删除进回收站

## 运行
```bash
python media_library.py
```
环境变量 `MEDIA_BASE` 指定数据目录。
