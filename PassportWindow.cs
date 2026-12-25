// One visible Ministry form per check. The parent passes the number through stdin.
using System;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class PassportWindow : Form
{
    private const string MinistryUrl = "https://passport.mfa.gov.ua/";
    private const string StatusPath = "/Home/CurrentSessionStatus";
    private readonly WebView2 browser = new WebView2 { Dock = DockStyle.Fill };
    private readonly Timer deadline = new Timer();
    private readonly string directory;
    private readonly string code;
    private readonly Result result;
    private bool finished;

    private sealed class Result
    {
        public string[][] rows = new string[0][];
        public string message = "";
        public int status;
        public string error = "cancelled";
    }

    private PassportWindow(string directory, int seconds, string code, Result result)
    {
        this.directory = directory;
        this.code = code;
        this.result = result;
        Text = "Passport Tracker  |  passport.mfa.gov.ua";
        ClientSize = new Size(940, 690);
        StartPosition = FormStartPosition.CenterScreen;
        Controls.Add(browser);
        deadline.Interval = seconds * 1000;
        deadline.Tick += (s, e) => Finish("timeout");
        FormClosing += (s, e) => { finished = true; deadline.Dispose(); };
    }

    private static bool Official(string address)
    {
        Uri url;
        return Uri.TryCreate(address, UriKind.Absolute, out url)
            && url.Scheme == "https" && url.Host == "passport.mfa.gov.ua"
            && url.IsDefaultPort && url.UserInfo.Length == 0;
    }

    private void Finish(string error)
    {
        if (finished) return;
        finished = true;
        result.error = error;
        // Close outside the WebView callback so COM can finish dispatching the event.
        BeginInvoke(new Action(Close));
    }

    protected override async void OnShown(EventArgs e)
    {
        base.OnShown(e);
        deadline.Start();
        try
        {
            var environment = await CoreWebView2Environment.CreateAsync(null, directory);
            if (finished) return;
            await browser.EnsureCoreWebView2Async(environment);
            if (finished) return;
            var web = browser.CoreWebView2;
            web.Settings.AreHostObjectsAllowed = false;
            web.Settings.IsWebMessageEnabled = false;
            web.Settings.IsPasswordAutosaveEnabled = false;
            web.Settings.IsGeneralAutofillEnabled = false;
            web.NewWindowRequested += (sender, args) => args.Handled = true;
            web.DownloadStarting += (sender, args) => args.Cancel = true;
            web.NavigationStarting += (sender, args) => {
                if (!Official(args.Uri))
                {
                    args.Cancel = true;
                    Finish("denied");
                }
            };
            web.WebResourceResponseReceived += (sender, args) => {
                if (finished || !Official(args.Request.Uri)) return;
                var uri = new Uri(args.Request.Uri);
                if (!String.Equals(uri.AbsolutePath, StatusPath, StringComparison.OrdinalIgnoreCase)) return;
                result.status = args.Response.StatusCode;
                if (result.status >= 400) Finish("");
            };
            web.ProcessFailed += (sender, args) => Finish("unexpected");
            web.Navigate(MinistryUrl);
            await ReadForm(web);
        }
        catch
        {
            Finish("startup");
        }
    }

    // Only interact with the published form. Leave any verification UI to the user.
    private const string Submit = @"
        (() => {
            if (location.origin !== 'https://passport.mfa.gov.ua' ||
                document.readyState !== 'complete') return false;
            const form = document.querySelector('#formSessionId');
            if (!form || new URL(form.action).origin !== location.origin) return false;
            const field = form.querySelector('input[name=userId]');
            const send = form.querySelector('input[type=submit]');
            if (![field,send].every(el => el && !el.disabled &&
                    el.getClientRects().length && getComputedStyle(el).visibility === 'visible')) return false;
            if (document.querySelector('#statusResultId table td')) return null;
            field.value = 'TRACKING_NUMBER';
            form.requestSubmit(send);
            return true;
        })()";

    private const string Read = @"
        (() => {
            if (location.origin !== 'https://passport.mfa.gov.ua') return null;
            const result = document.querySelector('#statusResultId');
            if (!result || !result.getClientRects().length) return null;
            const rows = Array.from(result.querySelectorAll('table tr'))
                .filter(row => row.getClientRects().length)
                .map(row => Array.from(row.cells, cell => cell.innerText));
            const message = result.innerText.trim();
            if (!result.querySelector('td') && (!message ||
                /^(завантаження|очікуйте|пошук|loading|please wait)[. …]*$/i.test(message))) return null;
            return {rows, message};
        })()";

    private async Task ReadForm(CoreWebView2 web)
    {
        bool submitted = false;
        string previous = null;
        var json = new JavaScriptSerializer();
        try
        {
            while (!finished)
            {
                await Task.Delay(250);
                if (finished) return;
                if (!Official(web.Source)) continue;
                if (!submitted)
                {
                    string state = await web.ExecuteScriptAsync(Submit.Replace("TRACKING_NUMBER", code));
                    if (state == "false") continue;
                    if (state != "true") { Finish("unexpected"); return; }
                    submitted = true;
                    continue;
                }
                if (result.status == 0) continue;
                string contents = await web.ExecuteScriptAsync(Read);
                if (finished || contents == "null") continue;
                // Allow the Ministry page to finish replacing its loading message.
                if (contents != previous) { previous = contents; continue; }
                var data = json.Deserialize<Result>(contents);
                foreach (var row in data.rows)
                    foreach (var cell in row)
                        if (cell.Contains(code)) { Finish("unexpected"); return; }
                result.rows = data.rows;
                result.message = data.message.Replace(code, "");
                Finish("");
            }
        }
        catch
        {
            Finish("unexpected");
        }
    }

    [STAThread]
    private static void Main(string[] args)
    {
        var result = new Result();
        try
        {
            int seconds;
            string code = Console.ReadLine();
            if (args.Length != 2 || !Path.IsPathRooted(args[0]) ||
                !Int32.TryParse(args[1], out seconds) || seconds < 1 || seconds > 3600 ||
                code == null || !Regex.IsMatch(code, @"\A[0-9]{7}\z"))
            {
                result.error = "unexpected";
            }
            else
            {
                Application.EnableVisualStyles();
                Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
                using (var window = new PassportWindow(args[0], seconds, code, result))
                    Application.Run(window);
            }
        }
        catch
        {
            result.error = "startup";
        }
        using (var output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)))
            output.WriteLine(new JavaScriptSerializer().Serialize(result));
    }
}
