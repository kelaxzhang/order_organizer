using System;
using System.IO;
using System.Threading;
using System.Runtime.InteropServices;
using System.Windows.Threading;
using Forms = System.Windows.Forms;
namespace CFID {
 static class NativeHost {
  [DllImport("user32.dll")]static extern bool ShowWindow(IntPtr window,int command);
  [DllImport("user32.dll")]static extern bool SetForegroundWindow(IntPtr window);
  static void Reveal(NativeWorkbench window){var handle=new System.Windows.Interop.WindowInteropHelper(window).Handle;ShowWindow(handle,window.WindowState==System.Windows.WindowState.Maximized?3:9);SetForegroundWindow(handle);window.Activate();}
  static string EventName(string root){return "Local\\CFIDWorkbench-Show-"+Common.Hash(root).Substring(0,20);}
  public static void Activate(string root){try{using(var signal=EventWaitHandle.OpenExisting(EventName(root)))signal.Set();}catch{}}
  public static void Run(string url,string root,bool show,string smoke){
   var application=new System.Windows.Application{ShutdownMode=System.Windows.ShutdownMode.OnExplicitShutdown};NativeWorkbench window=null;
   Action open=()=>{if(window==null){window=new NativeWorkbench(url,root);window.Closed+=(s,e)=>{window=null;application.Shutdown();};application.MainWindow=window;window.Show();if(smoke!=null)window.BeginSmoke(smoke);else Reveal(window);}else{if(window.WindowState==System.Windows.WindowState.Minimized)window.WindowState=System.Windows.WindowState.Normal;window.Show();Reveal(window);}};
   using(var signal=new EventWaitHandle(false,EventResetMode.AutoReset,EventName(root)))using(var tray=new Forms.NotifyIcon())using(var menu=new Forms.ContextMenuStrip()){
    var registered=ThreadPool.RegisterWaitForSingleObject(signal,(s,timeout)=>application.Dispatcher.BeginInvoke(open),null,Timeout.Infinite,false);
    tray.Icon=System.Drawing.Icon.ExtractAssociatedIcon(Forms.Application.ExecutablePath);tray.Text="CFID 客户工作台";tray.ContextMenuStrip=menu;tray.Visible=true;
    menu.Items.Add("打开工作台",null,(s,e)=>application.Dispatcher.BeginInvoke(open));menu.Items.Add("打开资料文件夹",null,(s,e)=>Common.Open(root));menu.Items.Add(new Forms.ToolStripSeparator());menu.Items.Add("退出工作台",null,(s,e)=>application.Shutdown());tray.DoubleClick+=(s,e)=>application.Dispatcher.BeginInvoke(open);
    application.DispatcherUnhandledException+=(s,e)=>{File.AppendAllText(Path.Combine(root,"logs","native.log"),e.Exception.ToString()+Environment.NewLine);System.Windows.MessageBox.Show(e.Exception.Message,"CFID 工作台");e.Handled=true;};
    application.Exit+=(s,e)=>{registered.Unregister(null);tray.Visible=false;Common.Stop(root);};
    if(show)open();application.Run();
   }
  }
 }
}
