# 课中促课从3分钟变成3秒，我的IM数据有救了

我是一位入职了不久的萌新老师。入职后我发现，每节课我都要做三件事：

1.  回答学生 IM（要求3分钟内）
    
2.  找未到课学生
    
3.  群发提醒 + 电话跟进
    

我想专心回好IM。所以我做了一个小工具：Classflow Agent

[《Classflow Agent使用手册》](https://alidocs.dingtalk.com/api/doc/transit?dentryUuid=YMyQA2dXW792qoPNIMkA3GY0JzlwrZgb&queryString=utm_medium%3Ddingdoc_doc_plugin_card%26utm_source%3Ddingdoc_doc)++请使用管理员运行++[害羞]

它能做一件事：

**完全接手课中促学工作**

至少可以保证，一直到需要打电话跟进前，都可以专心回复IM

我们老师就这样：[客服]（每次看到就想起客服小祥有人懂吗）

**试用了一周，学生IM使用率增加了20%，IM3分钟回复增加20%**

觉得还算好用，稍微花了点时间完善了下，分享给老师们使用

原流程：

（勾选班级 → 勾选条件 → 筛选 → 复制 → 群发）\* （2轮 ~ 3轮）用时大概**3分钟**

现流程：

（课前配置 → 点击发送） \*（2轮 ~ 3轮） 用时：**3秒**[惊讶]

++**效率提升 60 倍！**++[偷笑]

---

[请至钉钉文档查看附件《classflow\_agent\_v1.0.0\_first\_release.zip》](https://alidocs.dingtalk.com/i/nodes/ydxXB52LJq73MwLQHQ9GngnZWqjMp697?iframeQuery=anchorId%3DX02mn27zvgurvlocp0hptc&rnd=0.162282975041258)

**来吧，展示！**

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/8737d19d-5f39-4606-a34f-8119e065cd94.png "Classflow Agent界面")

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/628553bc-5bd6-421c-b059-0b9266e323f2.png "课前配置步骤")

上课之前同步一次当前班级参数，后续 ++**定时全自动群发**++[摸摸]

其实同步班级参数这件事，和自己手动群发是一样的。

区别在于**不占用你课堂的时间**，而且一次配置可以自动发几次，还**整理出可视化名单**

## 手动执行：

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/1e770ff2-c1c9-4a3f-a441-6604fe84aaca.png "手动执行结果（往下翻能看到学生名字）")

这里点击一键群发也可以直接帮你操作到只需要你按下发送键[微笑]

## 自动执行

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/722d3b14-cdfc-411d-9da9-8da7cb741ae5.png "自动一键群发执行结果（文案配置可自定义）")

自动一键群发是直接在后台帮你操作到这个界面，**你只需要点下发送，用时1秒**[惊喜]

## 完课情况查看

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/30f27089-88dd-448c-bca8-84232687f79c.png "完课情况查看结果")

这里是看一个班的完课情况哦[可怜]

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/74a9f298-71b5-4962-9806-7bbdd1287363.png "导出学情表结果")

不过，支持导出三个班总体的学情表，会带着学生的备注，方便电话沟通。

其实这个学情表就是**最新的完课跟进表格，**带有**电话沟通优先级**[惊喜]太好了脑子丢掉了

## 其他功能

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/c7c13edf-01b3-4fa2-90db-a8ecb1c8fdd9.png "技术参数界面")

等等...你的意思是说，可以发到我的钉钉上？

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/78288a3d-d346-4e8e-a152-01995d962922.png?x-oss-process=image/crop,x_0,y_0,w_624,h_636/ignore-error,1 "钉钉推送内容")

还真可以！而且继续发掘教学流程痛点，可能会真正使用Agent，对接起来很舒服了！

![image.png](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/pLdn55X5KbL5Bno8/img/70fe0654-b1cd-4200-b9a8-e7d92d045fe2.png)

同时支持最小化隐藏到系统托盘，给你更无负担的体验~[可怜]快来试试吧~

## 后续更新计划

更多CRM操作自动化

接入Agent，使用Skills进行更智能的自动化

帮帮团电话小助手（一键查询学生手机号和缺课情况）

## 小白说

契机是因为第一周的时候急症住了院，只能求医生勉强逃出来把两天直播上了，但把促课工作落下了。所以想做个促课的小工具。

开发基于谷歌浏览器调试模式，请尽量使用谷歌浏览器~