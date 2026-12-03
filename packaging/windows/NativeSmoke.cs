using System;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
namespace CFID {
 partial class NativeWorkbench {
  internal void BeginSmoke(string path){int ticks=0;var timer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(180)};timer.Tick+=(s,e)=>{if(!loaded){if(++ticks>160){timer.Stop();File.WriteAllText(path,J.Json(J.D("ok",false,"error","资料读取超时")));Close();}return;}timer.Stop();try{
    string folder=Path.GetDirectoryName(Path.GetFullPath(path));Directory.CreateDirectory(folder);Width=1280;Height=780;
    foreach(string name in new[]{"业务总览","客户订单","客户跟进","业务追踪","资料接收"}){Navigate(name);UpdateLayout();var image=new RenderTargetBitmap((int)ActualWidth,(int)ActualHeight,96,96,PixelFormats.Pbgra32);image.Render(this);var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(image));using(var stream=File.Create(Path.Combine(folder,"native-"+name+".png")))encoder.Save(stream);}
    query=J.S(J.A(work,"orders").FirstOrDefault(),"ref");customerID="";Navigate("客户订单");if(J.A(work,"orders").Count>0&&(currentGrid==null||currentGrid.Items.Count==0))throw new Exception("原生订单搜索未找到原有订单");query="";
    OpenAssistant("设置");UpdateLayout();if(FindPassword(this)!=null&&FindPassword(this).Password!="")throw new Exception("设置界面不能回显密钥");
    int previews=0;foreach(string kind in new[]{"erp","warehouse"}){var document=J.A(overview,"documents").FirstOrDefault(x=>J.S(x,"kind")==kind);if(document==null)continue;var prepared=J.O((Path.GetExtension(J.S(document,"name"))==".txt"?api.Call("/api/intake-preview",J.D("name",J.S(document,"name"),"text",System.Text.Encoding.UTF8.GetString(api.Download("/api/original?id="+Uri.EscapeDataString(J.S(document,"id")))))):api.Upload(J.S(document,"name"),api.Download("/api/original?id="+Uri.EscapeDataString(J.S(document,"id"))))));if(J.A(prepared,"rows").Count==0)throw new Exception("原生文件预览未读到订单或货物");var result=api.Call("/api/intake-commit",J.D("token",J.S(prepared,"token")));if(!(J.V(result,"duplicate") is bool)||!(bool)J.V(result,"duplicate"))throw new Exception("重复文件未被保护");previews++;}
    var source=J.A(J.A(work,"orders").FirstOrDefault(),"sources").FirstOrDefault();if(source!=null){var sheet=api.Call("/api/sheet?id="+Uri.EscapeDataString(J.S(source,"sheet_id"))+"&limit=10");if(J.A(sheet,"rows").Count==0)throw new Exception("来源表格未读到行");}
    if(HasBrowser(this))throw new Exception("界面不能包含浏览器控件");Width=1000;Height=660;Navigate("客户订单");UpdateLayout();
    File.WriteAllText(path,J.Json(J.D("ok",true,"native_framework","WPF","browser_controls",0,"views",5,"orders",J.A(work,"orders").Count,"customers",J.A(work,"customers").Count,"search",true,"narrow_window",ActualWidth,"password_not_displayed",true,"real_file_preview_and_duplicate_checks",previews,"source_rows",true)));
   }catch(Exception ex){File.WriteAllText(path,J.Json(J.D("ok",false,"error",ex.ToString())));}Close();};timer.Start();}
  static bool HasBrowser(DependencyObject node){if(node is WebBrowser)return true;for(int i=0;i<VisualTreeHelper.GetChildrenCount(node);i++)if(HasBrowser(VisualTreeHelper.GetChild(node,i)))return true;return false;}
  static PasswordBox FindPassword(DependencyObject node){if(node is PasswordBox)return (PasswordBox)node;for(int i=0;i<VisualTreeHelper.GetChildrenCount(node);i++){var found=FindPassword(VisualTreeHelper.GetChild(node,i));if(found!=null)return found;}return null;}
 }
}
