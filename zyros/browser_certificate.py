"""Observe the WebView2 leaf without granting certificate exceptions."""
import logging
import threading

log = logging.getLogger(__name__)


def read_certificate(window, url: str) -> str:
    """Called off the UI thread, for an address supplied by the local server."""
    done = threading.Event()
    result = []
    controls = []
    try:
        from System import Action, Uri
        from Microsoft.Web.WebView2.WinForms import WebView2
        from Microsoft.Web.WebView2.Core import CoreWebView2ServerCertificateErrorAction

        parent = window.native.webview

        def certificate_error(sender, args):
            args.Action = CoreWebView2ServerCertificateErrorAction.Cancel
            try:
                if not done.is_set() and args.RequestUri == url:
                    result.append(args.ServerCertificate.ToPemEncoding())
            finally:
                done.set()

        def ready(sender, args):
            try:
                if not args.IsSuccess or done.is_set():
                    done.set()
                    return
                core = sender.CoreWebView2
                core.Settings.IsScriptEnabled = False
                core.ServerCertificateErrorDetected += certificate_error
                sender.Source = Uri(url)
            except Exception:
                log.exception("WebView2 certificate navigation failed")
                done.set()

        def navigation_done(sender, args):
            done.set()

        def start():
            try:
                if done.is_set():
                    return
                view = WebView2()
                controls.append(view)
                view.CoreWebView2InitializationCompleted += ready
                view.NavigationCompleted += navigation_done
                view.EnsureCoreWebView2Async(parent.CoreWebView2.Environment)
            except Exception:
                log.exception("WebView2 certificate probe failed")
                done.set()

        def close():
            if controls:
                controls.pop().Dispose()

        parent.BeginInvoke(Action(start))
        try:
            if done.wait(5) and result:
                return result[0]
        finally:
            done.set()
            parent.BeginInvoke(Action(close))
    except Exception:
        log.exception("WebView2 certificate probe unavailable")
    return ""
