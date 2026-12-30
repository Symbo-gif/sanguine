// Sanguine's administrator side: reads every hardware sensor and applies the few
// settings listed in Set(). It talks only over a named pipe that the signed-in user
// can open from this PC; there is no network port. One JSON object per line.
//
// Compiled by install-helper.ps1 with the C# compiler that ships with Windows (C# 5).
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Diagnostics.Eventing.Reader;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Management;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using LibreHardwareMonitor.Hardware;

class Fan
{
    public ISensor Sensor;
    public string Id, Name;
    public FanPlan Plan = new FanPlan();
    public bool Held;       // we are currently driving it
    public bool Nudge;
}

// NVIDIA's management library, for the one thing nvidia-smi can't do: clock offsets.
static class Nvml
{
    [StructLayout(LayoutKind.Sequential)]
    struct ClockOffset { public uint Version, Type, PState; public int Offset, Min, Max; }

    [DllImport("nvml.dll")] static extern int nvmlInit_v2();
    [DllImport("nvml.dll")] static extern int nvmlShutdown();
    [DllImport("nvml.dll")] static extern int nvmlDeviceGetHandleByIndex_v2(uint index, out IntPtr device);
    [DllImport("nvml.dll")] static extern int nvmlDeviceGetClockOffsets(IntPtr device, ref ClockOffset info);
    [DllImport("nvml.dll")] static extern int nvmlDeviceSetClockOffsets(IntPtr device, ref ClockOffset info);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr LoadLibraryW(string path);

    const uint Core = 0, Memory = 2;

    // A fresh session each time, so a driver restart can't leave a dead handle behind.
    static void With(Action<IntPtr> work)
    {
        LoadLibraryW(Path.Combine(Environment.SystemDirectory, "nvml.dll"));
        Need(nvmlInit_v2());
        try { IntPtr d; Need(nvmlDeviceGetHandleByIndex_v2(0, out d)); work(d); }
        finally { nvmlShutdown(); }
    }

    static void Need(int code)
    {
        if (code != 0) throw new Refused("The graphics driver refused the clock offset (error " + code + ")");
    }

    static ClockOffset Ask(uint type, int offset)
    {
        return new ClockOffset { Version = (uint)Marshal.SizeOf(typeof(ClockOffset)) | 1u << 24, Type = type, PState = 0, Offset = offset };
    }

    static void Put(IntPtr d, uint type, int offset)
    {
        ClockOffset o = Ask(type, offset); Need(nvmlDeviceSetClockOffsets(d, ref o));
        o = Ask(type, 0); Need(nvmlDeviceGetClockOffsets(d, ref o));
        if (o.Offset != offset) throw new Refused("The graphics card didn't take the clock offset");
    }

    public static void Set(int core, int memory)
    {
        With(d => { Put(d, Core, core); Put(d, Memory, memory); });
    }

    public static bool Supported()
    {
        try { With(d => { ClockOffset o = Ask(Core, 0); Need(nvmlDeviceGetClockOffsets(d, ref o)); }); return true; }
        catch (Exception) { return false; }
    }
}

static class Program
{
    const string PipeName = "sanguine-helper";
    static readonly object Gate = new object();
    static readonly string Sys = Environment.GetFolderPath(Environment.SpecialFolder.System);
    static Computer computer;
    static List<Fan> fans = new List<Fan>();
    static readonly Guard guard = new Guard();
    static List<object[]> sensors = new List<object[]>();
    static Dictionary<string, object> gpu = new Dictionary<string, object>();
    static List<Dictionary<string, object>> adapters = new List<Dictionary<string, object>>();
    static Dictionary<string, object> nic = new Dictionary<string, object>();
    static string nicName;

    // Network card options offered, with their "off" and "on" registry values.
    static readonly Dictionary<string, string[]> NicOptions = new Dictionary<string, string[]> {
        { "*EEE", new[] { "0", "1" } }, { "EnableGreenEthernet", new[] { "0", "1" } },
        { "PowerSavingMode", new[] { "0", "1" } }, { "*InterruptModeration", new[] { "0", "1" } },
        { "*FlowControl", new[] { "0", "3" } }, { "*WakeOnMagicPacket", new[] { "0", "1" } } };

    static int Main()
    {
        bool first;
        using (new Mutex(true, @"Global\SanguineHelper", out first))
        {
            if (!first) return 0;
            computer = new Computer {
                IsCpuEnabled = true, IsGpuEnabled = true, IsMemoryEnabled = true,
                IsMotherboardEnabled = true, IsStorageEnabled = true, IsControllerEnabled = true,
                IsPsuEnabled = true };
            computer.Open();
            AppDomain.CurrentDomain.ProcessExit += delegate { Release(); };
            UpdateSensors();
            FindFans();
            Quietly(LoadCurves);
            Quietly(ReadGpu);
            Quietly(delegate { GpuClock(0); });   // start from a known state
            Quietly(StartTuning);
            Quietly(ReadNetwork);
            for (int i = 0; i < 3; i++) Start(Serve);
            Start(NetworkLoop);
            for (int n = 0; ; n++)
            {
                Quietly(delegate { if (n % 2 == 0) UpdateSensors(); DriveFans(); });
                Thread.Sleep(1000);
            }
        }
    }

    static void Start(ThreadStart f) { new Thread(f) { IsBackground = true }.Start(); }

    static void Quietly(Action f)
    {
        try { f(); }
        catch (Exception e) { Trace.WriteLine(e); }
    }

    // -- sensors --------------------------------------------------------------
    static IEnumerable<IHardware> Hardware()
    {
        foreach (IHardware h in computer.Hardware)
        {
            yield return h;
            foreach (IHardware s in h.SubHardware) yield return s;
        }
    }

    static object Num(float? v)
    {
        if (v == null || float.IsNaN(v.Value) || float.IsInfinity(v.Value)) return null;
        return Math.Round((double)v.Value, 3);
    }

    static int round;

    static void UpdateSensors()
    {
        bool all = round++ % 10 == 0;        // drives and memory change slowly: every 20 s
        lock (Gate)
        {
            var list = new List<object[]>();
            foreach (IHardware h in Hardware())
            {
                bool slow = h.HardwareType == HardwareType.Storage || h.HardwareType == HardwareType.Memory;
                if (all || !slow) h.Update();
                foreach (ISensor s in h.Sensors)
                    list.Add(new object[] { h.Name, s.Identifier.ToString(), s.SensorType.ToString(),
                                            s.Name, Num(s.Value), Num(s.Min), Num(s.Max) });
            }
            sensors = list;
        }
    }

    static float? Hottest(string prefix)
    {
        float? top = null;
        foreach (IHardware h in Hardware())
            if (h.Identifier.ToString().StartsWith(prefix))
                foreach (ISensor s in h.Sensors)
                    if (s.SensorType == SensorType.Temperature && s.Value > 0 && !s.Name.Contains("Hot Spot")
                        && !s.Name.Contains("Distance") && (top == null || s.Value > top)) top = s.Value;
        return top;
    }

    // -- fans -----------------------------------------------------------------
    static void FindFans()
    {
        bool omen16L = computer.Hardware.Any(h => h.Name.Contains("8D31"));
        foreach (IHardware h in Hardware())
            foreach (ISensor s in h.Sensors)
            {
                if (s.SensorType != SensorType.Control || s.Control == null) continue;
                string id = s.Identifier.ToString(), name = s.Name;
                // On the OMEN 16L board the first channel follows CPU temperature.
                if (omen16L && id.EndsWith("it8631e/0/control/0")) name = "CPU fan";
                if (omen16L && id.EndsWith("it8631e/0/control/1")) name = "Case fan";
                if (name == "GPU Fan") name = "GPU fan";
                fans.Add(new Fan { Sensor = s, Id = id, Name = name });
            }
    }

    // Runs every second. HP's own service (and some boards) pull the fans back
    // towards automatic, so a held speed has to be written again each time.
    static void DriveFans()
    {
        lock (Gate)
        {
            float? cpu = Hottest("/amdcpu") ?? Hottest("/intelcpu"), g = Hottest("/gpu");
            guard.Look(cpu, g);
            foreach (Fan f in fans)
            {
                int? want = guard.Apply(f.Plan.Step(cpu, g));
                if (want == null)
                {
                    if (f.Held) { f.Sensor.Control.SetDefault(); f.Held = false; }
                    continue;
                }
                // The library skips a write when the value is unchanged, so alternate
                // by an amount too small to matter.
                f.Nudge = !f.Nudge;
                f.Sensor.Control.SetSoftware(want.Value - (f.Nudge ? 0.5f : 0f));
                f.Held = true;
            }
        }
    }

    // Curves outlive a restart. The file sits beside the program, where only
    // administrators can write, and is checked like any other request.
    static readonly string CurveFile = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "curves.json");

    static void SaveCurves()
    {
        var all = fans.Where(f => f.Plan.Curve != null).ToDictionary(f => f.Id, f => (object)new Dictionary<string, object> {
            { "curve", f.Plan.Curve.Plain() }, { "on", f.Plan.OnCurve } });
        File.WriteAllText(CurveFile, new JavaScriptSerializer().Serialize(all));
    }

    static void LoadCurves()
    {
        if (!File.Exists(CurveFile)) return;
        var all = new JavaScriptSerializer().Deserialize<Dictionary<string, Dictionary<string, object>>>(File.ReadAllText(CurveFile));
        foreach (Fan f in fans)
        {
            Dictionary<string, object> saved;
            if (!all.TryGetValue(f.Id, out saved)) continue;
            f.Plan.Curve = Curve.Parse(saved["curve"]);
            f.Plan.Use(null, true.Equals(saved["on"]));
        }
    }

    static Fan FanById(string id)
    {
        Fan f = fans.FirstOrDefault(x => x.Id == id);
        if (f == null) throw new Refused("Unknown fan");
        return f;
    }

    static void Release()
    {
        Quietly(delegate { if (tuning != null && tuning.Active) Nvml.Set(0, 0); });
        Quietly(delegate {
            lock (Gate) foreach (Fan f in fans) if (f.Held) f.Sensor.Control.SetDefault();
            computer.Close();
        });
    }

    // -- graphics card ----------------------------------------------------------
    static string Run(string exe, string args, IDictionary<string, string> env = null)
    {
        var info = new ProcessStartInfo(exe, args) {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true };
        if (env != null) foreach (var e in env) info.EnvironmentVariables[e.Key] = e.Value;
        using (Process p = Process.Start(info))
        {
            var err = p.StandardError.ReadToEndAsync();
            var read = p.StandardOutput.ReadToEndAsync();
            if (!p.WaitForExit(25000)) { p.Kill(); throw new Refused("Windows took too long to answer"); }
            if (p.ExitCode != 0)
            {
                string why = Regex.Replace((err.Result + " " + read.Result).Trim(), @"\s+", " ");
                throw new Refused(why.Length > 200 ? why.Substring(0, 200) : why);
            }
            return read.Result;
        }
    }

    static string Smi(string args) { return Run(Path.Combine(Sys, "nvidia-smi.exe"), "-i 0 " + args); }

    static void ReadGpu()
    {
        string[] v = Smi("--query-gpu=power.limit,power.min_limit,power.max_limit,power.default_limit,clocks.max.gr"
                         + " --format=csv,noheader,nounits").Split(',');
        string[] keys = { "power", "power_min", "power_max", "power_default", "clock_max" };
        var d = new Dictionary<string, object>(gpu);
        for (int i = 0; i < keys.Length && i < v.Length; i++)
        {
            double x;
            d[keys[i]] = double.TryParse(v[i].Trim(), System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture, out x) ? (object)(int)Math.Round(x) : null;
        }
        lock (Gate) gpu = d;
    }

    static void GpuClock(int cap)
    {
        Smi(cap == 0 ? "-rgc" : "-lgc 210," + cap);
        lock (Gate) gpu["clock_cap"] = cap;
    }

    // -- clock offsets -----------------------------------------------------------
    // Kept apart from the fans: a stuck graphics driver must never hold up cooling.
    static readonly object TuneGate = new object();
    static readonly Stopwatch clock = Stopwatch.StartNew();
    static readonly string TuneFile = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "tune.json");
    static Tuning tuning;
    static volatile Dictionary<string, object> tuneState;
    static DateTime resetsSeen;

    static double Now { get { return clock.Elapsed.TotalSeconds; } }

    static void StartTuning()
    {
        if (!Nvml.Supported()) return;
        var t = new Tuning(Nvml.Set);
        Quietly(delegate {
            if (!File.Exists(TuneFile)) return;
            int[] v = new JavaScriptSerializer().Deserialize<int[]>(File.ReadAllText(TuneFile));
            if (v.Length == 2) t.Saved = v;   // offered again, never applied by itself
        });
        t.Stock("");                          // start from a known state
        tuning = t; tuneState = t.Plain();
        Start(delegate { while (true) { Thread.Sleep(1000); Quietly(WatchTuning); } });
    }

    // Windows logs it when the graphics driver hangs and is restarted.
    static bool DriverReset()
    {
        string since = resetsSeen.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ");
        string q = "*[System[((Provider[@Name='Display'] and EventID=4101) or (Provider[@Name='nvlddmkm'] and "
                 + "(EventID=13 or EventID=14 or EventID=153))) and TimeCreated[@SystemTime>'" + since + "']]]";
        using (var r = new EventLogReader(new EventLogQuery("System", PathType.LogName, q)))
        using (EventRecord e = r.ReadEvent())
        {
            if (e == null) return false;
            resetsSeen = DateTime.Now;
            return true;
        }
    }

    static void WatchTuning()
    {
        lock (TuneGate)
        {
            if (!tuning.Active) return;
            bool reset = false;
            Quietly(delegate { reset = DriverReset(); });
            tuning.Watch(Now, reset);
            tuneState = tuning.Plain();
        }
    }

    static void Tune(Dictionary<string, object> msg)
    {
        if (tuning == null) throw new Refused("This graphics card doesn't support clock offsets");
        lock (TuneGate)
        {
            try
            {
                switch (msg["action"] as string)
                {
                    case "try":
                        if (!tuning.Active) resetsSeen = DateTime.Now;
                        tuning.Try(Whole(msg["core"], -1000, 1000), Whole(msg["mem"], -2000, 6000), Now); break;
                    case "beat": tuning.Beat(Now); break;
                    case "keep":
                        if (DriverReset()) tuning.Watch(Now, true);
                        tuning.Keep(Now);
                        File.WriteAllText(TuneFile, new JavaScriptSerializer().Serialize(tuning.Saved)); break;
                    case "undo": tuning.Undo(""); break;
                    case "stock": tuning.Stock(""); break;
                    default: throw new Refused("Unknown request");
                }
            }
            finally { tuneState = tuning.Plain(); }
        }
    }

    // -- network ------------------------------------------------------------------
    static IEnumerable<ManagementObject> Query(string wql)
    {
        using (var s = new ManagementObjectSearcher(@"root\StandardCimv2", wql))
            foreach (ManagementObject o in s.Get()) yield return o;
    }

    static void ReadNetwork()
    {
        var list = new List<Dictionary<string, object>>();
        string wired = null;
        foreach (var o in Query("SELECT Name, InterfaceDescription, State, MediaConnectState, NdisPhysicalMedium, InterfaceOperationalStatus FROM MSFT_NetAdapter WHERE HardwareInterface = TRUE"))
        {
            // State: 0 unknown, 1 present, 2 started, 3 disabled
            int state = Convert.ToInt32(o["State"] ?? 0), medium = Convert.ToInt32(o["NdisPhysicalMedium"] ?? 0);
            if (state != 2 && state != 3) continue;
            // Leftovers of replaced drivers say "started" but "not present" (6).
            if (state == 2 && Convert.ToInt32(o["InterfaceOperationalStatus"] ?? 0) == 6) continue;
            string kind = medium == 9 ? "wifi" : medium == 14 ? "ethernet" : "other";
            if (kind == "ethernet" && wired == null) wired = (string)o["Name"];
            list.Add(new Dictionary<string, object> { { "name", o["Name"] }, { "about", o["InterfaceDescription"] },
                { "enabled", state == 2 }, { "connected", Convert.ToInt32(o["MediaConnectState"] ?? 0) == 1 }, { "kind", kind } });
        }
        var options = new Dictionary<string, object>();
        if (wired != null)
            foreach (var o in Query("SELECT Name, RegistryKeyword, RegistryValue FROM MSFT_NetAdapterAdvancedPropertySettingData"))
            {
                string key = o["RegistryKeyword"] as string; var val = o["RegistryValue"] as string[];
                if ((string)o["Name"] == wired && key != null && NicOptions.ContainsKey(key) && val != null && val.Length > 0)
                    options[key] = val[0] != NicOptions[key][0];
            }
        lock (Gate) { adapters = list; nic = options; nicName = wired; }
    }

    static void NetworkLoop()
    {
        while (true) { Thread.Sleep(15000); Quietly(ReadNetwork); Quietly(ReadGpu); }
    }

    // Values travel as environment variables, never as part of the command text.
    static void PowerShell(string command, params string[] values)
    {
        var env = new Dictionary<string, string>();
        for (int i = 0; i < values.Length; i++) env["SANGUINE_" + i] = values[i];
        Run(Path.Combine(Sys, @"WindowsPowerShell\v1.0\powershell.exe"),
            "-NoProfile -NonInteractive -Command \"$ErrorActionPreference='Stop'; " + command + "\"", env);
    }

    // -- requests -------------------------------------------------------------------
    static bool Flag(object v) { if (v is bool) return (bool)v; throw new Refused("Expected on or off"); }

    static int Whole(object v, int lo, int hi)
    {
        if (v is int && (int)v >= lo && (int)v <= hi) return (int)v;
        throw new Refused("Expected a whole number from " + lo + " to " + hi);
    }

    static int GpuNumber(string key)
    {
        object v; lock (Gate) gpu.TryGetValue(key, out v);
        if (v == null) throw new Refused("This graphics card doesn't support that");
        return (int)v;
    }

    static void Set(string name, object value)
    {
        if (name == "fan_max") { bool on = Flag(value); lock (Gate) guard.Max = on; DriveFans(); }
        else if (name.StartsWith("fan:"))
        {
            Fan f = FanById(name.Substring(4));
            string word = value as string;
            if (word == "curve" && f.Plan.Curve == null) throw new Refused("Set up a curve for this fan first");
            int? speed = word == "auto" || word == "curve" ? (int?)null : Whole(value, Curve.MinFan, 100);
            lock (Gate) { f.Plan.Use(speed, word == "curve"); SaveCurves(); }
            DriveFans();
        }
        else if (name.StartsWith("curve:"))
        {
            Fan f = FanById(name.Substring(6)); Curve c = Curve.Parse(value);
            lock (Gate) { f.Plan.Curve = c; f.Plan.Use(null, true); SaveCurves(); }
            DriveFans();
        }
        else if (name == "gpu_power")
        {
            Smi("-pl " + Whole(value, GpuNumber("power_min"), GpuNumber("power_max")));
            ReadGpu();
        }
        else if (name == "gpu_clock")
        {
            int cap = value is int && (int)value == 0 ? 0 : Whole(value, 600, GpuNumber("clock_max"));
            GpuClock(cap);
        }
        else if (name.StartsWith("adapter:"))
        {
            bool on = Flag(value); string target = name.Substring(8);
            lock (Gate) if (!adapters.Any(a => (string)a["name"] == target)) throw new Refused("Unknown adapter");
            PowerShell((on ? "Enable" : "Disable") + "-NetAdapter -Name $env:SANGUINE_0 -Confirm:$false", target);
            ReadNetwork();
        }
        else if (name.StartsWith("nic:"))
        {
            bool on = Flag(value); string key = name.Substring(4), target;
            lock (Gate) { if (!nic.ContainsKey(key)) throw new Refused("This network card doesn't have that option"); target = nicName; }
            PowerShell("Set-NetAdapterAdvancedProperty -Name $env:SANGUINE_0 -RegistryKeyword $env:SANGUINE_1 -RegistryValue $env:SANGUINE_2",
                       target, key, NicOptions[key][on ? 1 : 0]);
            ReadNetwork();
        }
        else throw new Refused("Unknown setting");
    }

    static object State()
    {
        lock (Gate) return new Dictionary<string, object> {
            { "sensors", sensors }, { "fan_max", guard.Max }, { "too_hot", guard.TooHot }, { "gpu", gpu },
            { "adapters", adapters }, { "nic", nic }, { "nic_name", nicName }, { "tune", tuneState },
            { "fans", fans.Select(f => new Dictionary<string, object> {
                { "id", f.Id }, { "name", f.Name }, { "mode", f.Plan.Mode }, { "manual", f.Plan.Manual },
                { "curve", f.Plan.Curve == null ? null : f.Plan.Curve.Plain() }, { "duty", Num(f.Sensor.Value) } }).ToList() } };
    }

    static void Serve()
    {
        var json = new JavaScriptSerializer { MaxJsonLength = 8 << 20 };
        var acl = new PipeSecurity();
        acl.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null),
            PipeAccessRights.FullControl, AccessControlType.Deny));
        acl.AddAccessRule(new PipeAccessRule(WindowsIdentity.GetCurrent().User,
            PipeAccessRights.FullControl, AccessControlType.Allow));
        while (true)
        {
            try
            {
                using (var pipe = new NamedPipeServerStream(PipeName, PipeDirection.InOut, 3,
                       PipeTransmissionMode.Byte, PipeOptions.None, 4096, 1 << 16, acl))
                {
                    pipe.WaitForConnection();
                    var line = new List<byte>();
                    int b;
                    while ((b = pipe.ReadByte()) >= 0)
                    {
                        if (b != '\n') { line.Add((byte)b); if (line.Count > 4096) break; continue; }
                        byte[] reply = Encoding.UTF8.GetBytes(json.Serialize(Answer(json, line.ToArray())) + "\n");
                        line.Clear();
                        pipe.Write(reply, 0, reply.Length);
                    }
                }
            }
            catch (IOException) { }          // the dashboard closed
            catch (Exception e) { Trace.WriteLine(e); Thread.Sleep(500); }
        }
    }

    static object Answer(JavaScriptSerializer json, byte[] line)
    {
        try
        {
            var msg = json.Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(line));
            string op = msg["op"] as string;
            if (op == "set") Set(msg["name"] as string ?? "", msg["value"]);
            else if (op == "tune") Tune(msg);
            else if (op != "state") throw new Refused("Unknown request");
            return new Dictionary<string, object> { { "ok", true }, { "data", State() } };
        }
        catch (Exception e)
        {
            return new Dictionary<string, object> { { "ok", false }, { "error", e is Refused ? e.Message : e.GetType().Name } };
        }
    }
}
