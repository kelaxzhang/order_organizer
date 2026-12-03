using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Windows.Forms;
using Microsoft.Win32;

namespace CFID {
 static class Installer {
  public static string Warnings="";
  public static string Install(string root,string dataRoot,bool shortcuts,bool migrate,bool test,Action<int,string> progress){
   Warnings="";root=Path.GetFullPath(root);Directory.CreateDirectory(root);string versions=Path.Combine(root,"versions");Directory.CreateDirectory(versions);Directory.CreateDirectory(dataRoot);Directory.CreateDirectory(Path.Combine(dataRoot,"logs"));
   string version=Path.Combine(versions,BuildInfo.BuildId);string stage=Path.Combine(versions,"stage-"+Guid.NewGuid().ToString("N"));
   try{
    if(!File.Exists(Path.Combine(version,".complete"))){
     Directory.CreateDirectory(stage);
     using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("CFID.Payload"))using(var zip=new ZipArchive(stream,ZipArchiveMode.Read)){
      int count=0;foreach(var entry in zip.Entries){
       string path=Path.GetFullPath(Path.Combine(stage,entry.FullName.Replace('/',Path.DirectorySeparatorChar)));
       if(!path.StartsWith(stage+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new Exception("安装包路径校验失败");
       if(entry.FullName.EndsWith("/")){Directory.CreateDirectory(path);continue;}
       Directory.CreateDirectory(Path.GetDirectoryName(path));using(var input=entry.Open())using(var output=File.Create(path))input.CopyTo(output);
       count++;progress(count*75/zip.Entries.Count,"正在安装运行环境与工作台…");
      }
     }
     progress(78,"正在校验程序文件…");
     foreach(string line in File.ReadAllLines(Path.Combine(stage,"payload.sha256"),Encoding.UTF8)){
      if(line.Length<66)continue;string expected=line.Substring(0,64),relative=line.Substring(66);string file=Path.GetFullPath(Path.Combine(stage,relative.Replace('/',Path.DirectorySeparatorChar)));
      if(!file.StartsWith(stage+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new Exception("文件校验路径无效");
      using(var sha=SHA256.Create())using(var data=File.OpenRead(file))if(BitConverter.ToString(sha.ComputeHash(data)).Replace("-","").ToLowerInvariant()!=expected)throw new Exception("文件完整性校验失败："+relative);
     }
     File.WriteAllText(Path.Combine(stage,".complete"),BuildInfo.BuildId,Encoding.UTF8);
     if(Directory.Exists(version))throw new Exception("检测到未完成的同版本安装，请选择修复或重新安装。");
     Directory.Move(stage,version);
    }
    progress(81,"正在检查内置运行环境…");
    string checkFile=Path.Combine(dataRoot,"logs","installation-check.json");
    using(var check=Common.Python(version,"--data-root "+Common.Quote(dataRoot)+" --self-test "+Common.Quote(checkFile),Path.Combine(dataRoot,"logs","installation-check.log"))){if(!check.WaitForExit(60000)){try{check.Kill();}catch{}throw new Exception("运行环境检查超时，请重试。客户资料已保留。");}if(check.ExitCode!=0)throw new Exception("运行环境检查失败，详情见："+Path.Combine(dataRoot,"logs","installation-check.log"));}
    progress(84,"正在准备资料保存位置…");
    if(migrate&&Directory.Exists(BuildInfo.LegacyRoot)&&!File.Exists(Path.Combine(dataRoot,"data","cfid.sqlite3"))){
     progress(87,"正在迁入本机已有资料，原资料会保留…");
     using(var p=Common.Python(version,"--data-root "+Common.Quote(dataRoot)+" --migrate-source "+Common.Quote(BuildInfo.LegacyRoot),Path.Combine(dataRoot,"logs","migration.log"))){p.WaitForExit();if(p.ExitCode!=0)throw new Exception("程序已安装，但现有资料迁入未完成。请查看资料文件夹中的 migration.log。");}
    }
    Common.Stop(dataRoot);Common.CloseLaunchers(root);
    string uninstaller=Path.Combine(root,"Uninstall.exe");File.Copy(Path.Combine(version,"Uninstall.exe"),uninstaller,true);File.Copy(Path.Combine(version,"CFID.exe"),Path.Combine(root,"CFID.exe"),true);File.WriteAllText(Path.Combine(root,"current.txt"),version,Encoding.UTF8);
    if(!test){
     progress(93,"正在创建启动入口…");
     string start=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs),"CFID 客户工作台");
     TryShortcut(Path.Combine(start,"CFID 客户工作台.lnk"),Path.Combine(version,"CFID.exe"),version,dataRoot);
     TryShortcut(Path.Combine(start,"卸载 CFID 客户工作台.lnk"),uninstaller,root,dataRoot);
     if(shortcuts)TryShortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"CFID 客户工作台.lnk"),Path.Combine(version,"CFID.exe"),version,dataRoot);
     using(var key=Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\CFIDWorkbench")){
      key.SetValue("DisplayName","CFID 客户工作台");key.SetValue("DisplayVersion",BuildInfo.Version);key.SetValue("Publisher","CFID");key.SetValue("InstallLocation",root);key.SetValue("DisplayIcon",Path.Combine(version,"CFID.exe"));key.SetValue("UninstallString",Common.Quote(uninstaller));key.SetValue("NoModify",1);key.SetValue("NoRepair",1);
     }
    }else{Shortcut(Path.Combine(root,"CFID-test.lnk"),Path.Combine(version,"CFID.exe"),version);}
    // This stable copy gives a direct launch path even if Windows denies shortcuts.
    File.WriteAllText(Path.Combine(root,"打开工作台.cmd"),"@echo off\r\nstart \"\" \"%~dp0CFID.exe\"\r\n",new UTF8Encoding(false));
    progress(100,"安装完成");return Path.Combine(version,"CFID.exe");
   }finally{if(Directory.Exists(stage)){string checkedPath=Path.GetFullPath(stage);if(checkedPath.StartsWith(Path.GetFullPath(versions)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))Directory.Delete(checkedPath,true);}}
  }
  static void TryShortcut(string path,string target,string working,string dataRoot){
   try{Shortcut(path,target,working);}catch(Exception e){Warnings+="快捷方式未能创建："+path+Environment.NewLine;File.AppendAllText(Path.Combine(dataRoot,"logs","shortcut.log"),DateTime.Now+" "+path+Environment.NewLine+e.ToString()+Environment.NewLine,Encoding.UTF8);}
  }
  static void Shortcut(string path,string target,string working){
   Exception failure=null;var thread=new Thread(()=>{object obj=null;try{
    Directory.CreateDirectory(Path.GetDirectoryName(path));obj=new ShellLink();var link=(IShellLinkW)obj;link.SetPath(Path.GetFullPath(target));link.SetWorkingDirectory(Path.GetFullPath(working));link.SetDescription("CFID 客户工作台");link.SetIconLocation(target,0);((IPersistFile)obj).Save(Path.GetFullPath(path),true);
    if(!File.Exists(path)||new FileInfo(path).Length<76)throw new IOException("快捷方式未保存完整。");
   }catch(Exception e){failure=e;}finally{if(obj!=null&&Marshal.IsComObject(obj))Marshal.FinalReleaseComObject(obj);}});
   thread.SetApartmentState(ApartmentState.STA);thread.Start();thread.Join();if(failure!=null)throw failure;
  }
  [ComImport,Guid("00021401-0000-0000-C000-000000000046")] class ShellLink{}
  [ComImport,Guid("000214F9-0000-0000-C000-000000000046"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)] interface IShellLinkW{
   void GetPath([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder path,int max,IntPtr data,uint flags);void GetIDList(out IntPtr id);void SetIDList(IntPtr id);void GetDescription([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder text,int max);void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);void GetWorkingDirectory([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder text,int max);void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string text);void GetArguments([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder text,int max);void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string text);void GetHotkey(out short key);void SetHotkey(short key);void GetShowCmd(out int cmd);void SetShowCmd(int cmd);void GetIconLocation([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder text,int max,out int index);void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string text,int index);void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string text,uint reserved);void Resolve(IntPtr hwnd,uint flags);void SetPath([MarshalAs(UnmanagedType.LPWStr)] string text);
  }
 }
 class SetupForm:Form {
  Button install;ProgressBar progress;Label status;CheckBox desktop,migrate,run;string[] arguments;bool installing;
  public SetupForm(string[] args){
   arguments=args;Text="安装 CFID 客户工作台";ClientSize=new Size(540,410);FormBorderStyle=FormBorderStyle.FixedDialog;MaximizeBox=false;MinimizeBox=false;StartPosition=FormStartPosition.CenterScreen;BackColor=Color.FromArgb(250,250,248);Font=new Font("Microsoft YaHei UI",10);Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
   Controls.Add(new Label{Text="CFID 客户工作台",Font=new Font("Microsoft YaHei UI",21,FontStyle.Regular),AutoSize=true,Location=new Point(30,28)});
   Controls.Add(new Label{Text="订单、客户与仓库资料，集中整理。",AutoSize=true,Location=new Point(33,82),ForeColor=Color.DimGray});
   Controls.Add(new Label{Text="版本 "+BuildInfo.Version+"    Windows 64 位    内置运行环境",AutoSize=true,Location=new Point(33,120)});
   Controls.Add(new Label{Text="安装位置："+Common.InstallRoot,MaximumSize=new Size(478,52),AutoSize=true,Location=new Point(33,154),ForeColor=Color.DimGray});
   desktop=new CheckBox{Text="创建桌面快捷方式",Checked=true,AutoSize=true,Location=new Point(33,211)};Controls.Add(desktop);
   bool existing=File.Exists(Path.Combine(BuildInfo.LegacyRoot,"data","cfid.sqlite3"))&&!File.Exists(Path.Combine(Common.DataRoot,"data","cfid.sqlite3"));
   migrate=new CheckBox{Text="迁入本机已有的工作台资料（原资料保留）",Checked=existing,Enabled=existing,AutoSize=true,Location=new Point(33,244)};Controls.Add(migrate);
   run=new CheckBox{Text="安装完成后打开工作台",Checked=true,AutoSize=true,Location=new Point(33,277)};Controls.Add(run);
   progress=new ProgressBar{Location=new Point(33,320),Size=new Size(474,8),Visible=false};Controls.Add(progress);
   status=new Label{Text="资料单独保存，更新或卸载程序时会保留。",AutoSize=true,Location=new Point(33,348),MaximumSize=new Size(310,50),ForeColor=Color.DimGray};Controls.Add(status);
   install=new Button{Text="安装",Location=new Point(393,344),Size=new Size(114,42),FlatStyle=FlatStyle.Flat,BackColor=Color.FromArgb(38,38,36),ForeColor=Color.White};Controls.Add(install);AcceptButton=install;install.Click+=InstallClick;
   FormClosing+=(s,e)=>{if(installing)e.Cancel=true;};
  }
  async void InstallClick(object sender,EventArgs e){
   if(install.Text=="完成"){Close();return;}
   installing=true;install.Enabled=false;desktop.Enabled=false;migrate.Enabled=false;run.Enabled=false;progress.Visible=true;
   bool wantDesktop=desktop.Checked,wantMigrate=migrate.Checked,wantRun=run.Checked;
   try{
    string launcher=await Task.Run(()=>Installer.Install(Common.InstallRoot,Common.DataRoot,wantDesktop,wantMigrate,false,(n,t)=>BeginInvoke(new Action(()=>{progress.Value=n;status.Text=t;}))));
    installing=false;install.Text="完成";install.Enabled=true;status.Text=Installer.Warnings.Length==0?"安装完成，可以从桌面或开始菜单启动。":"程序已安装；部分快捷方式受系统限制，可直接打开工作台。";
    if(Installer.Warnings.Length>0)MessageBox.Show("程序已安装，客户资料已保留。\n\n"+Installer.Warnings+"\n可以使用安装目录中的“打开工作台.cmd”启动。","快捷方式提示",MessageBoxButtons.OK,MessageBoxIcon.Information);
    if(wantRun)Process.Start(new ProcessStartInfo(launcher){UseShellExecute=true});
   }catch(Exception ex){installing=false;install.Enabled=true;install.Text="安装";MessageBox.Show(ex.Message,"安装未完成",MessageBoxButtons.OK,MessageBoxIcon.Error);}
  }
 }
 static class SetupApp {
  [STAThread] static void Main(string[] args){
   Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
   if(Common.Has(args,"/silent")){
    if(Common.Has(args,"/repair-current")){
     string log=Path.Combine(Common.DataRoot,"logs","upgrade-install.log");Directory.CreateDirectory(Path.GetDirectoryName(log));
     try{string exe=Task.Run(()=>Installer.Install(Common.InstallRoot,Common.DataRoot,true,false,false,(n,t)=>{})).GetAwaiter().GetResult();File.AppendAllText(log,DateTime.Now+" 升级完成 "+BuildInfo.Version+Environment.NewLine,Encoding.UTF8);}
     catch(Exception ex){File.AppendAllText(log,ex.ToString()+Environment.NewLine,Encoding.UTF8);Environment.ExitCode=1;}return;
    }
    string test=Common.Arg(args,"/test-root");if(test==null){Environment.ExitCode=2;return;}
    try{string root=Path.Combine(Path.GetFullPath(test),"program"),data=Path.Combine(Path.GetFullPath(test),"userdata");Directory.CreateDirectory(test);string exe=Task.Run(()=>Installer.Install(root,data,false,false,true,(n,t)=>{})).GetAwaiter().GetResult();File.WriteAllText(Path.Combine(test,"install-result.txt"),exe,Encoding.UTF8);}
    catch(Exception ex){File.WriteAllText(Path.Combine(Path.GetFullPath(test),"install-error.txt"),ex.ToString(),Encoding.UTF8);Environment.ExitCode=1;}return;
   }
   Application.Run(new SetupForm(args));
  }
 }
 static class Uninstaller {
  [STAThread] static void Main(string[] args){
   Application.EnableVisualStyles();string root=Common.InstallRoot;string test=Common.Arg(args,"/test-root");if(test!=null)root=Path.Combine(Path.GetFullPath(test),"program");
   bool cleanup=Common.Has(args,"/cleanup");
   if(!cleanup){
    if(test==null&&MessageBox.Show("卸载 CFID 客户工作台？\n\n客户资料与备份会保留，重新安装后可继续使用。","卸载工作台",MessageBoxButtons.OKCancel,MessageBoxIcon.Question)!=DialogResult.OK)return;
    string copy=Path.Combine(Path.GetTempPath(),"CFID-Uninstall-"+Guid.NewGuid().ToString("N")+".exe");File.Copy(Application.ExecutablePath,copy);
    string parameters="/cleanup /parent "+Process.GetCurrentProcess().Id+(test!=null?" /test-root "+Common.Quote(test):"");Process.Start(new ProcessStartInfo(copy,parameters){UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden});return;
   }
   try{
    string parent=Common.Arg(args,"/parent");if(parent!=null)try{Process.GetProcessById(int.Parse(parent)).WaitForExit(10000);}catch{}
    string data=test==null?Common.DataRoot:Path.Combine(Path.GetFullPath(test),"userdata");Common.Stop(data);
    // Only stop launcher processes whose image is inside this exact installation.
    Common.CloseLaunchers(root);
    Thread.Sleep(600);
    if(Directory.Exists(root))Directory.Delete(root,true);
    if(test==null){
     string desktop=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"CFID 客户工作台.lnk");if(File.Exists(desktop))File.Delete(desktop);
     string start=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs),"CFID 客户工作台");if(Directory.Exists(start))Directory.Delete(start,true);
     Registry.CurrentUser.DeleteSubKeyTree(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\CFIDWorkbench",false);
     MessageBox.Show("程序已卸载。客户资料与备份已保留。","CFID 客户工作台");
    }
   }catch(Exception ex){if(test==null)MessageBox.Show("部分文件尚在使用，请关闭工作台后重试。\n"+ex.Message,"卸载未完成");Environment.ExitCode=1;}
  }
 }
}
