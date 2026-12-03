using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using System.Collections.Generic;

namespace CFID {
 static class Common {
  public static string InstallRoot {get{return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs","CFIDWorkbench");}}
  public static string DataRoot {get{return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"CFIDWorkbench");}}
  public static string Quote(string value){return "\""+value.Replace("\"", "\\\"")+"\"";}
  public static string Hash(string value){using(var h=SHA256.Create())return BitConverter.ToString(h.ComputeHash(Encoding.UTF8.GetBytes(value))).Replace("-", "").ToLowerInvariant();}
  public static string Arg(string[] args,string key){for(int i=0;i+1<args.Length;i++)if(args[i]==key)return args[i+1];return null;}
  public static bool Has(string[] args,string key){return Array.IndexOf(args,key)>=0;}
  public static string ReadUrl(string root){
   try{var x=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,"data","runtime.json")));string url=(string)x["url"];if(!url.StartsWith("http://127.0.0.1:"))return null;return url;}catch{return null;}
  }
  public static bool Healthy(string url,string root){
   if(url==null)return false;
   try{var r=(HttpWebRequest)WebRequest.Create(url+"/api/health");r.Timeout=800;using(var s=r.GetResponse())using(var rd=new StreamReader(s.GetResponseStream())){var x=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(rd.ReadToEnd());return (string)x["app"]=="cfid-full-v1"&&(string)x["root"]==Hash(Path.GetFullPath(root)).Substring(0,12);}}catch{return false;}
  }
  public static void Stop(string root){string url=ReadUrl(root);if(!Healthy(url,root))return;try{var r=(HttpWebRequest)WebRequest.Create(url+"/api/shutdown");r.Method="POST";r.ContentType="application/json";r.Headers["Origin"]=url;r.Timeout=3000;byte[] b=Encoding.UTF8.GetBytes("{}");r.ContentLength=b.Length;using(var s=r.GetRequestStream())s.Write(b,0,b.Length);using(var res=r.GetResponse()){} }catch{} }
  public static void Open(string url){Process.Start(new ProcessStartInfo(url){UseShellExecute=true});}
  public static void CloseLaunchers(string root){foreach(var process in Process.GetProcessesByName("CFID"))try{if(process.MainModule.FileName.StartsWith(Path.GetFullPath(root)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)){process.Kill();process.WaitForExit(5000);}}catch{}}
  public static Process Python(string versionRoot,string arguments,string log){
   var p=new Process();p.StartInfo=new ProcessStartInfo(Path.Combine(versionRoot,"runtime","python.exe"),"-I -B -X utf8 "+Quote(Path.Combine(versionRoot,"app","desktop_bootstrap.py"))+" "+arguments){WorkingDirectory=Path.Combine(versionRoot,"app"),UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden,RedirectStandardOutput=true,RedirectStandardError=true};
   object gate=new object();DataReceivedEventHandler handler=(sender,e)=>{if(e.Data!=null)try{lock(gate)File.AppendAllText(log,e.Data+Environment.NewLine,Encoding.UTF8);}catch{}};
   p.OutputDataReceived+=handler;p.ErrorDataReceived+=handler;p.Start();p.BeginOutputReadLine();p.BeginErrorReadLine();return p;
  }
 }
 static class DesktopApp {
  [STAThread] static void Main(string[] args){
   Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
   string versionRoot=AppDomain.CurrentDomain.BaseDirectory;string root=Common.Arg(args,"--data-root")??Common.DataRoot;root=Path.GetFullPath(root);Directory.CreateDirectory(root);Directory.CreateDirectory(Path.Combine(root,"logs"));
   string log=Path.Combine(root,"logs","startup.log");
   try{
    if(!Directory.Exists(Path.Combine(versionRoot,"runtime"))&&File.Exists(Path.Combine(versionRoot,"current.txt"))){string selected=Path.GetFullPath(File.ReadAllText(Path.Combine(versionRoot,"current.txt"),Encoding.UTF8).Trim());if(!selected.StartsWith(Path.GetFullPath(Path.Combine(versionRoot,"versions"))+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new Exception("安装目录不完整，请重新运行安装包修复。");versionRoot=selected;}
    string selfTest=Common.Arg(args,"--self-test");if(selfTest!=null){using(var check=Common.Python(versionRoot,"--data-root "+Common.Quote(root)+" --self-test "+Common.Quote(selfTest),log)){check.WaitForExit();Environment.ExitCode=check.ExitCode;}return;}
    bool created;using(var mutex=new Mutex(true,"Local\\CFIDWorkbench-"+Common.Hash(root).Substring(0,20),out created)){
     if(!created){for(int i=0;i<30;i++){string current=Common.ReadUrl(root);if(Common.Healthy(current,root)){if(!Common.Has(args,"--no-browser"))NativeHost.Activate(root);return;}Thread.Sleep(200);}throw new Exception("工作台正在启动，请稍后再打开。");}
     string url=Common.ReadUrl(root);Process server=null;
     if(!Common.Healthy(url,root)){
      server=Common.Python(versionRoot,"--data-root "+Common.Quote(root)+" --port "+(Common.Arg(args,"--port")??"8890"),log);
      for(int i=0;i<100;i++){url=Common.ReadUrl(root);if(Common.Healthy(url,root))break;if(server.HasExited)throw new Exception("工作台未能启动，请查看日志："+log);Thread.Sleep(150);}
      if(!Common.Healthy(url,root))throw new Exception("启动时间较长，请稍后重试。日志："+log);
     }
     NativeHost.Run(url,root,!Common.Has(args,"--no-browser"),Common.Arg(args,"--native-smoke"));
    }
   }catch(Exception ex){File.AppendAllText(log,ex.ToString(),Encoding.UTF8);if(!Common.Has(args,"--no-browser"))MessageBox.Show(ex.Message,"CFID 客户工作台",MessageBoxButtons.OK,MessageBoxIcon.Error);Environment.ExitCode=1;}
  }
 }
}
