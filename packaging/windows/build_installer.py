from __future__ import annotations
from pathlib import Path
import hashlib,importlib.metadata as metadata,json,os,shutil,subprocess,sys,zipfile
from PIL import Image,ImageDraw,ImageFont

sys.stdout.reconfigure(encoding='utf-8')
ROOT=Path(__file__).resolve().parents[2]
SOURCE=ROOT/'app'
BUILD=ROOT/'build'/'windows-package'
OUT=ROOT/'release'
RUNTIME=Path(sys.executable).resolve().parent
CSC=Path(r'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe')
VERSION='1.4.0'
MODULES=['server.py','domain.py','intake.py','document_management.py','review_engine.py','workspace_policy.py','workspace_engine.py','todo_explanations.py','agent_provider.py','agent_history.py','agent_evidence.py','agent_engine.py','business_memory.py','business_insights.py','followup_agent.py']

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def compile_exe(output,entry,sources,resource=None):
    args=[str(CSC),'/nologo','/target:winexe','/platform:x64','/optimize+','/main:'+entry,'/out:'+str(output),'/win32icon:'+str(BUILD/'CFID.ico'),'/win32manifest:'+str(Path(__file__).with_name('application.manifest'))]
    args += ['/reference:'+x for x in ['System.dll','System.Core.dll','System.Data.dll','System.Xaml.dll','System.Windows.Forms.dll','System.Drawing.dll','System.Web.Extensions.dll','System.IO.Compression.dll','System.IO.Compression.FileSystem.dll','Microsoft.CSharp.dll']]
    args += ['/reference:'+str(CSC.parent/'WPF'/x) for x in ['PresentationFramework.dll','PresentationCore.dll','WindowsBase.dll']]
    if resource:args.append('/resource:'+str(resource)+',CFID.Payload')
    args.extend(map(str,sources));result=subprocess.run(args,capture_output=True,text=True,encoding='utf-8',errors='replace')
    if result.returncode:raise RuntimeError(result.stdout+'\n'+result.stderr)

def main():
    BUILD.mkdir(parents=True,exist_ok=True);OUT.mkdir(parents=True,exist_ok=True)
    payload=BUILD/'payload'
    if payload.exists():
        payload.resolve().relative_to(BUILD.resolve());shutil.rmtree(payload)
    app=payload/'app';app.mkdir(parents=True)
    for name in MODULES:shutil.copy2(SOURCE/name,app/name)
    shutil.copy2(Path(__file__).with_name('desktop_bootstrap.py'),app/'desktop_bootstrap.py')
    shutil.copytree(SOURCE/'web',app/'web')
    runtime=payload/'runtime';runtime.mkdir()
    for f in RUNTIME.iterdir():
        if f.is_file() and (f.suffix.lower() in ['.exe','.dll'] or f.name=='LICENSE.txt'):shutil.copy2(f,runtime/f.name)
    ignore=shutil.ignore_patterns('site-packages','__pycache__','*.pyc','test','tests','idlelib','tkinter','ensurepip','venv')
    shutil.copytree(RUNTIME/'Lib',runtime/'Lib',ignore=ignore)
    shutil.copytree(RUNTIME/'DLLs',runtime/'DLLs',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    site=runtime/'Lib'/'site-packages';site.mkdir()
    package_info={}
    for name in ['openpyxl','et_xmlfile']:
        package=metadata.distribution(name);package_info[name]=package.version
        shutil.copytree(RUNTIME/'Lib'/'site-packages'/name,site/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc','tests'))
        shutil.copytree(Path(package._path),site/Path(package._path).name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    image=Image.new('RGBA',(256,256),'#fafaf8');draw=ImageDraw.Draw(image);draw.rounded_rectangle((5,5,251,251),radius=38,fill='#292b28');font=ImageFont.truetype(r'C:\Windows\Fonts\seguisb.ttf',126);box=draw.textbbox((0,0),'CF',font=font);draw.text(((256-(box[2]-box[0]))/2,(256-(box[3]-box[1]))/2-box[1]),'CF',font=font,fill='#fafaf8');image.save(BUILD/'CFID.ico',sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
    inputs=[SOURCE/n for n in MODULES]+list((SOURCE/'web').glob('*'))+[Path(__file__),Path(__file__).with_name('Desktop.cs'),Path(__file__).with_name('Installer.cs'),Path(__file__).with_name('desktop_bootstrap.py')]+list(Path(__file__).parent.glob('Native*.cs'))
    source_hash=hashlib.sha256(''.join(sha(p) for p in inputs if p.is_file()).encode()).hexdigest()
    build_id=VERSION+'-'+source_hash[:10]
    legacy='""'
    info=BUILD/'BuildInfo.cs';info.write_text('using System.Reflection;\n[assembly: AssemblyTitle("CFID 客户工作台")]\n[assembly: AssemblyProduct("CFID 客户工作台")]\n[assembly: AssemblyCompany("CFID")]\n[assembly: AssemblyVersion("1.4.0.0")]\n[assembly: AssemblyFileVersion("1.4.0.0")]\nnamespace CFID { static class BuildInfo { public const string Version="'+VERSION+'"; public const string BuildId="'+build_id+'"; public const string LegacyRoot='+legacy+'; } }\n',encoding='utf-8')
    common=Path(__file__).with_name('Desktop.cs');installer=Path(__file__).with_name('Installer.cs');native=list(Path(__file__).parent.glob('Native*.cs'))
    compile_exe(payload/'CFID.exe','CFID.DesktopApp',[common,info]+native)
    compile_exe(payload/'Uninstall.exe','CFID.Uninstaller',[common,installer,info]+native)
    instructions='''CFID 客户工作台 1.4.0

双击桌面或开始菜单中的 CFID 客户工作台，打开原生 Windows 桌面窗口。界面采用 WPF 原生控件，不依赖 HTML 或浏览器。内置运行环境，无需另装 Python。

文件核对已提速：预读ERP及仓库原文后再交给助手，最多同时核对3笔，每单独立保存和撤回。已核对且资料未变的项目不重复请求模型；多份文件仍在预览时等待完成后再自动核对。

电脑与手机网页已适配；手机使用底部导航、纵向客户行和全屏助手。客户跟进中可请已接入的助手判断本页或单个客户，建议有来源、可撤回，资料变化后需重判。程序仍在电脑本地运行。

新增“客户跟进”：展示日/周/月的订单数量、次数和原币种金额，结合历史周期给出建议；历史不足只观察。可记录联系结果与下次跟进日期，并撤回联系记录。助手“经验”维护已确认的业务词典，支持中英法常见装货用语；订单详情可查看时间线，待办列出需要谁、缺什么及处理步骤。

右下角“订单助手”：对话查询客户、订单、销售员及出库依据；在“核对”中逐单查证，在“处理记录”中撤回最近一步或还原到保留步骤。查询不会修改资料。

默认 DeepSeek，在助手设置中保存 API Key 即可；接口与模型已有预设。也支持 OpenAI、Claude、Gemini 及其他兼容服务，其他服务可能需要接口地址和模型名。密钥使用当前 Windows 账户加密保存，不随安装包或数据备份导出。核对和查询会发送相关订单与仓库文字给所选模型，图片不发送。

首都仓记录优先用于同批次的实际数量核对；缺少对应仓库文字时可采用 ERP 明确出库登记。识别重复确认、追加、后补单号、旧装货指令、每日累计和后续放行。无依据保持未知，实质差额保留待办。助手显示查证动作和依据摘要，不展示模型内在思维。每单处理为独立可撤回步骤。

保留业务总览、客户订单、业务追踪、资料接收与既有界面。支持 ERP Excel 与仓库 DOCX 文本；订单按已收齐处理。

安装程序已改用 Windows 原生快捷方式接口，并在与普通安装相同的后台线程场景检查创建操作。即使桌面快捷方式受限制，也不会撤销已安装的程序；可从安装目录中的 CFID.exe 或“打开工作台.cmd”启动。安装时会检查内置运行环境。

程序：LocalAppData\\Programs\\CFIDWorkbench。资料：LocalAppData\\CFIDWorkbench\\data。更新和卸载保留客户资料。旧工作台资料可在安装时选择迁入，原资料继续保留。故障日志在资料目录旁的 logs 文件夹。

安装包不包含你的业务数据或 API Key。
'''
    (payload/'使用说明.txt').write_text(instructions,encoding='utf-8')
    manifest={'name':'CFID 客户工作台','version':VERSION,'build_id':build_id,'source_sha256':source_hash,'python':sys.version.split()[0],'packages':package_info,'platform':'windows-x64','personal_data_bundled':False}
    (payload/'version.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    files=sorted(p for p in payload.rglob('*') if p.is_file())
    (payload/'payload.sha256').write_text('\n'.join(sha(p)+'  '+p.relative_to(payload).as_posix() for p in files)+'\n',encoding='utf-8')
    archive=BUILD/'payload.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for p in sorted(payload.rglob('*')):
            if p.is_file():z.write(p,p.relative_to(payload).as_posix())
    output=OUT/'CFID客户工作台-安装包-v1.4.0.exe'
    compile_exe(output,'CFID.SetupApp',[common,installer,info]+native,archive)
    manifest.update(installer=output.name,installer_sha256=sha(output),installer_bytes=output.stat().st_size,payload_files=len(files)+1)
    (OUT/'版本与校验信息.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'安装说明.txt').write_text(instructions,encoding='utf-8')
    print(json.dumps(manifest,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
