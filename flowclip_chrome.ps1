param(
    [Parameter(Mandatory)][string]$Chrome,
    [Parameter(Mandatory)][string]$Directory,
    [Parameter(Mandatory)][string]$DisplayName,
    [long]$WindowHandle = 0,
    [string]$CommandPath = ''
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms
Add-Type @'
using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Collections.Generic;
public static class FlowClipWindows {
    [StructLayout(LayoutKind.Sequential)]
    public struct ScreenPoint { public int X; public int Y; }
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr window, uint command);
    [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr window, uint flags);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] private static extern IntPtr WindowFromPoint(ScreenPoint point);
    [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint x, uint y, uint data, UIntPtr extra);
    private delegate bool ChildCallback(IntPtr window, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumChildWindows(IntPtr window, ChildCallback callback, IntPtr data);
    [DllImport("user32.dll")] private static extern int GetDlgCtrlID(IntPtr window);
    [DllImport("user32.dll")] private static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] private static extern int GetClassName(IntPtr window, StringBuilder name, int capacity);
    [DllImport("user32.dll", CharSet=CharSet.Unicode, EntryPoint="SendMessageW")]
    private static extern IntPtr SendText(IntPtr window, uint message, IntPtr length, StringBuilder text);
    [DllImport("user32.dll", CharSet=CharSet.Unicode, EntryPoint="SendMessageW")]
    private static extern IntPtr SetText(IntPtr window, uint message, IntPtr unused, string text);
    [DllImport("user32.dll", EntryPoint="SendMessageW")]
    private static extern IntPtr SendCommand(IntPtr window, uint message, IntPtr first, IntPtr second);
    [StructLayout(LayoutKind.Sequential)]
    private struct GuiThread {
        public uint Size, Flags;
        public IntPtr Active, Focus, Capture, MenuOwner, MoveSize, Caret;
        public int Left, Top, Right, Bottom;
    }
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, IntPtr processId);
    [DllImport("user32.dll")] private static extern bool GetGUIThreadInfo(uint threadId, ref GuiThread info);
    public static bool SaveFieldHasFocus(IntPtr dialog, IntPtr edit) {
        if (GetForegroundWindow() != dialog) return false;
        var info = new GuiThread { Size = (uint)Marshal.SizeOf(typeof(GuiThread)) };
        return GetGUIThreadInfo(GetWindowThreadProcessId(dialog, IntPtr.Zero), ref info) && info.Focus == edit;
    }
    public static IntPtr FindDialogControl(IntPtr dialog, int controlId, string className) {
        var matches = new List<IntPtr>();
        EnumChildWindows(dialog, delegate(IntPtr window, IntPtr unused) {
            if (GetDlgCtrlID(window) == controlId) {
                var type = new StringBuilder(64);
                GetClassName(window, type, type.Capacity);
                if (type.ToString() == className) matches.Add(window);
            }
            return true;
        }, IntPtr.Zero);
        return matches.Count == 1 ? matches[0] : IntPtr.Zero;
    }
    public static string ReadFilename(IntPtr edit) {
        var text = new StringBuilder(32768);
        SendText(edit, 0x000D, new IntPtr(text.Capacity), text);
        return text.ToString();
    }
    public static bool WriteFilename(IntPtr edit, string filename) {
        SendCommand(edit, 0x00B1, IntPtr.Zero, new IntPtr(-1));
        SetText(edit, 0x00C2, new IntPtr(1), filename);
        return ReadFilename(edit) == filename;
    }
    public static string ReadSaveFormat(IntPtr dialog) {
        var selector = FindDialogControl(dialog, 1136, "ComboBox");
        if (selector == IntPtr.Zero) return "";
        var index = SendCommand(selector, 0x0147, IntPtr.Zero, IntPtr.Zero);
        if (index.ToInt64() < 0) return "";
        var capacity = SendCommand(selector, 0x0149, index, IntPtr.Zero).ToInt64();
        if (capacity < 1 || capacity > 1024) return "";
        var text = new StringBuilder((int)capacity + 1);
        SendText(selector, 0x0148, index, text);
        return text.ToString();
    }
    public static bool ClickSave(IntPtr dialog) {
        var button = FindDialogControl(dialog, 1, "Button");
        if (button == IntPtr.Zero || !IsWindowEnabled(button) ||
            ReadFilename(button).Replace("&", "") != "Save") return false;
        SendCommand(button, 0x00F5, IntPtr.Zero, IntPtr.Zero);
        return true;
    }
    public static bool PointBelongsTo(IntPtr expected, int x, int y) {
        var hit = WindowFromPoint(new ScreenPoint { X = x, Y = y });
        return hit != IntPtr.Zero && (hit == expected || GetAncestor(hit, 2) == expected);
    }
}
'@

$root = [System.Windows.Automation.AutomationElement]::RootElement
$children = [System.Windows.Automation.TreeScope]::Children
$descendants = [System.Windows.Automation.TreeScope]::Descendants
$any = [System.Windows.Automation.Condition]::TrueCondition
$automation = [System.Windows.Automation.AutomationElement]
$valuePattern = [System.Windows.Automation.ValuePattern]::Pattern
$togglePattern = [System.Windows.Automation.TogglePattern]::Pattern

function Find-Element($Parent, $Property, [string]$Value) {
    $condition = [System.Windows.Automation.PropertyCondition]::new($Property, $Value)
    return $Parent.FindFirst($descendants, $condition)
}

function Read-Address($Window) {
    $address = Find-Element $Window $automation::AutomationIdProperty 'view_1012'
    if ($null -ne $address) {
        return $address.GetCurrentPattern($valuePattern).Current.Value
    }
}

function Test-DownloadsPage($Window) {
    $address = (Read-Address $Window)
    return $address -match '^chrome://settings/downloads/?$'
}

function Find-DownloadPrompt($Window) {
    $exact = Find-Element $Window $automation::NameProperty 'Ask where to save each file before downloading'
    if ($null -ne $exact) { return $exact }
    $id = [System.Windows.Automation.PropertyCondition]::new($automation::AutomationIdProperty, 'control')
    $matches = @($Window.FindAll($descendants, $id) | Where-Object {
        $_.Current.Name -match '(?i)^Ask where to save each file before downloading\s*$'
    })
    if ($matches.Count -eq 1) { return $matches[0] }
    if ($matches.Count -gt 1) { throw 'Chrome exposed more than one download prompt control.' }

    # Some Chrome builds publish the Settings shadow DOM only in the raw UIA tree.
    $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
    $pending = [System.Collections.Generic.Queue[System.Windows.Automation.AutomationElement]]::new()
    $pending.Enqueue($Window)
    $rawMatches = @()
    $inspected = 0
    while ($pending.Count -gt 0 -and $inspected -lt 1600) {
        $element = $pending.Dequeue()
        $inspected++
        if ($element.Current.Name -ceq 'Ask where to save each file before downloading' -and
            -not $element.Current.IsOffscreen) {
            $candidate = $null
            if ($element.TryGetCurrentPattern($togglePattern, [ref]$candidate) -or
                $element.TryGetCurrentPattern($valuePattern, [ref]$candidate)) {
                $rawMatches += $element
            }
        }
        $child = $walker.GetFirstChild($element)
        while ($null -ne $child -and $pending.Count -lt 1600) {
            $pending.Enqueue($child)
            $child = $walker.GetNextSibling($child)
        }
    }
    if ($rawMatches.Count -eq 1 -and $pending.Count -eq 0) { return $rawMatches[0] }
}

function Read-DownloadPrompt($Control) {
    $pattern = $null
    if ($Control.TryGetCurrentPattern($togglePattern, [ref]$pattern)) {
        switch ($pattern.Current.ToggleState) {
            On { return $true }
            Off { return $false }
        }
    }
    if ($Control.TryGetCurrentPattern($valuePattern, [ref]$pattern)) {
        switch -Regex ($pattern.Current.Value.Trim()) {
            '^(on|true|checked|1)$' { return $true }
            '^(off|false|unchecked|0)$' { return $false }
        }
    }
    throw 'Chrome exposed the download prompt without a readable on or off state.'
}

function Open-Address($Window, [string]$Url) {
    $deadline = [DateTime]::UtcNow.AddSeconds(4)
    do {
        Activate-JobWindow $Window
        $address = Find-Element $Window $automation::AutomationIdProperty 'view_1012'
        if ($null -ne $address) {
            $address.SetFocus()
            if (Test-JobControlFocus $Window $address) { break }
        }
        Start-Sleep -Milliseconds 125
    } until ([DateTime]::UtcNow -ge $deadline)
    if ($null -eq $address -or -not (Test-JobControlFocus $Window $address)) {
        throw 'Chrome could not bring the verified address bar into focus. No navigation was sent.'
    }
    [System.Windows.Forms.SendKeys]::SendWait('^l')
    $address = Find-Element $Window $automation::AutomationIdProperty 'view_1012'
    if ($null -eq $address -or -not (Test-JobControlFocus $Window $address)) {
        throw 'Chrome focus moved before navigation.'
    }
    $clipboard = [System.Windows.Forms.Clipboard]::GetDataObject()
    try {
        [System.Windows.Forms.Clipboard]::SetText($Url)
        if (-not (Test-JobControlFocus $Window $address)) { throw 'Chrome focus moved before pasting the address.' }
        [System.Windows.Forms.SendKeys]::SendWait('^v')
        $deadline = [DateTime]::UtcNow.AddSeconds(3)
        do {
            $entered = Read-Address $Window
            if ($entered -ceq $Url -or "https://$entered" -ceq $Url) { break }
            Start-Sleep -Milliseconds 125
        } until ([DateTime]::UtcNow -ge $deadline)
        if (-not (Test-JobControlFocus $Window $address) -or
            ($entered -cne $Url -and "https://$entered" -cne $Url)) {
            throw 'Chrome did not expose the expected address before navigation.'
        }
        [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
    } finally {
        if ([System.Windows.Forms.Clipboard]::GetText() -ceq $Url) {
            if ($null -eq $clipboard) { [System.Windows.Forms.Clipboard]::Clear() }
            else { [System.Windows.Forms.Clipboard]::SetDataObject($clipboard, $true) }
        }
    }
}

function Read-FlowUrl($Window) {
    $address = Read-Address $Window
    if ($address -match '^flow\.google\.com(?:/|$)') { $address = "https://$address" }
    if ($address -notmatch '^https://flow\.google\.com(?:/|$)') {
        throw 'The verified Chrome window is no longer on Google Flow.'
    }
    return $address
}

function Find-Named($Window, [string]$Label, [string]$Kind = '') {
    $condition = [System.Windows.Automation.PropertyCondition]::new($automation::NameProperty, $Label)
    $found = @($Window.FindAll($descendants, $condition) | Where-Object {
        $_.Current.IsEnabled -and -not $_.Current.IsOffscreen -and
        (-not $Kind -or $_.Current.ControlType.ProgrammaticName -eq "ControlType.$Kind")
    })
    if ($found.Count -ne 1) { throw "Flow did not expose one enabled $Label control." }
    return $found[0]
}

function Wait-Named($Window, [string]$Label, [string]$Kind = '') {
    $deadline = [DateTime]::UtcNow.AddSeconds(4)
    do {
        try { return Find-Named $Window $Label $Kind } catch {
            if ([DateTime]::UtcNow -ge $deadline) { throw }
            Start-Sleep -Milliseconds 150
        }
    } while ($true)
}

function Invoke-FlowControl($Element) {
    $pattern = $null
    if ($Element.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
        $pattern.Invoke()
        return
    }
    if ($Element.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
        $pattern.Select()
        return
    }
    if ($Element.TryGetCurrentPattern($togglePattern, [ref]$pattern)) {
        $pattern.Toggle()
        return
    }
    if ($WindowHandle -and $request -and (Click-VerifiedControl $window $Element $request)) { return }
    throw "The verified Flow control $($Element.Current.Name) did not expose a supported action."
}

function Read-Selection($Element) {
    $pattern = $null
    if ($Element.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
        return $pattern.Current.IsSelected
    }
    if ($Element.TryGetCurrentPattern($togglePattern, [ref]$pattern)) {
        return $pattern.Current.ToggleState -eq [System.Windows.Automation.ToggleState]::On
    }
    throw "Flow selection state was unavailable for $($Element.Current.Name)."
}

function Select-FlowChoice($Window, [string]$Label) {
    $element = Wait-Named $Window $Label
    if (-not (Read-Selection $element)) { Invoke-FlowControl $element }
    $deadline = [DateTime]::UtcNow.AddSeconds(3)
    do {
        if (Read-Selection (Wait-Named $Window $Label)) { return }
        Start-Sleep -Milliseconds 150
    } until ([DateTime]::UtcNow -ge $deadline)
    throw "Flow did not confirm the selected option $Label."
}

function Read-Cost($Window) {
    $costs = @(Read-CreditLabels $Window '^\s*(\d+)\s+credits?\s*$' -VisibleOnly)
    if ($costs.Count -ne 1 -or $costs[0] -le 0) { throw 'The live clip cost could not be verified.' }
    return $costs[0]
}

function Read-CreditLabels($Scope, [string]$Format, [switch]$VisibleOnly) {
    # Chromium can expose the same link as a hyperlink, a text child, or both.
    $values = [System.Collections.Generic.HashSet[int]]::new()
    $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
    $pending = [System.Collections.Generic.Queue[System.Windows.Automation.AutomationElement]]::new()
    $pending.Enqueue($Scope)
    $visited = 0
    while ($pending.Count -gt 0 -and $visited -lt 2000) {
        $element = $pending.Dequeue()
        $visited++
        if (-not $VisibleOnly -or -not $element.Current.IsOffscreen) {
            foreach ($label in @($element.Current.Name, $element.Current.HelpText)) {
                if ($label -match $Format) { [void]$values.Add([int]$Matches[1]) }
            }
        }
        $child = $walker.GetFirstChild($element)
        while ($null -ne $child -and $pending.Count -lt 2000) {
            $pending.Enqueue($child)
            $child = $walker.GetNextSibling($child)
        }
    }
    if ($pending.Count -ne 0) { throw 'The Flow credit controls could not be searched completely.' }
    foreach ($value in $values) { $value }
}

function Find-AccountPanel($Window) {
    $panel = Find-Element $Window $automation::NameProperty 'Account settings'
    if ($null -ne $panel -and -not $panel.Current.IsOffscreen) { return $panel }
    $close = Find-Element $Window $automation::NameProperty 'Close account panel'
    if ($null -eq $close) { return }
    $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
    $ancestor = $walker.GetParent($close)
    for ($depth = 0; $depth -lt 10 -and $null -ne $ancestor; $depth++) {
        if ($ancestor.Current.Name -ceq 'Account settings') { return $ancestor }
        $ancestor = $walker.GetParent($ancestor)
    }
}

function Assert-Project($Window, [string]$Project) {
    if ((Read-FlowUrl $Window) -cne $Project) { throw 'The Flow project changed.' }
}

function Read-Composer($Window) {
    $composer = Find-Named $Window 'What do you want to create?' 'Edit'
    $pattern = $null
    if ($composer.TryGetCurrentPattern($valuePattern, [ref]$pattern)) {
        $value = $pattern.Current.Value
        if ($value) { return $value -replace '\r\n?', "`n" }
    }
    if ($composer.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) {
        $value = $pattern.DocumentRange.GetText(-1) -replace '\r\n?', "`n"
        return $value.TrimEnd("`n")
    }
    return ''
}

function Test-WithinElement($Element, $Ancestor) {
    $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
    for ($depth = 0; $depth -lt 12 -and $null -ne $Element; $depth++) {
        if (($Element.GetRuntimeId() -join '.') -ceq ($Ancestor.GetRuntimeId() -join '.')) { return $true }
        $Element = $walker.GetParent($Element)
    }
    return $false
}

function Test-JobControlFocus($Window, $Control) {
    if ([FlowClipWindows]::GetForegroundWindow().ToInt64() -ne $Window.Current.NativeWindowHandle) {
        return $false
    }
    return $Control.Current.HasKeyboardFocus -or (Test-WithinElement $automation::FocusedElement $Control)
}

function Activate-JobWindow($Window) {
    $pattern = $null
    if ($Window.TryGetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern, [ref]$pattern) -and
        $pattern.Current.WindowVisualState -eq [System.Windows.Automation.WindowVisualState]::Minimized) {
        if (-not $pattern.Current.CanMinimize) { throw 'The job window could not be restored.' }
        $pattern.SetWindowVisualState([System.Windows.Automation.WindowVisualState]::Normal)
    }
    $handle = [IntPtr]$Window.Current.NativeWindowHandle
    if ([FlowClipWindows]::GetForegroundWindow() -ne $handle) {
        [void][FlowClipWindows]::SetForegroundWindow($handle)
    }
}

function Click-VerifiedControl($Window, $Element, $Request, [switch]$RightClick) {
    Confirm-RunInputAllowed $Request
    if ([FlowClipWindows]::GetForegroundWindow().ToInt64() -ne $Window.Current.NativeWindowHandle) {
        return $false
    }
    $point = [System.Windows.Point]::new(0.0, 0.0)
    if (-not $Element.TryGetClickablePoint([ref]$point)) {
        $bounds = $Element.Current.BoundingRectangle
        if ($bounds.IsEmpty -or $bounds.Width -lt 2 -or $bounds.Height -lt 2) { return $false }
        $point = [System.Windows.Point]::new($bounds.X + $bounds.Width / 2, $bounds.Y + $bounds.Height / 2)
    }
    if (-not (Test-ControlHit $Window $Element $point)) { return $false }
    $original = [System.Windows.Forms.Cursor]::Position
    try {
        if (-not [FlowClipWindows]::SetCursorPos([int]$point.X, [int]$point.Y)) { return $false }
        if ([FlowClipWindows]::GetForegroundWindow().ToInt64() -ne $Window.Current.NativeWindowHandle -or
            -not (Test-ControlHit $Window $Element $point)) { return $false }
        Confirm-RunInputAllowed $Request
        if ($RightClick) {
            [FlowClipWindows]::mouse_event(0x0008, 0, 0, 0, [UIntPtr]::Zero)
            [FlowClipWindows]::mouse_event(0x0010, 0, 0, 0, [UIntPtr]::Zero)
        } else {
            [FlowClipWindows]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
            [FlowClipWindows]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
        }
        return $true
    } finally {
        $cursor = [System.Windows.Forms.Cursor]::Position
        if ($cursor.X -eq [int]$point.X -and $cursor.Y -eq [int]$point.Y) {
            [void][FlowClipWindows]::SetCursorPos($original.X, $original.Y)
        }
    }
}

function Test-ControlHit($Window, $Element, $Point) {
    $hit = $automation::FromPoint($Point)
    if (Test-WithinElement $hit $Element) { return $true }
    if ($Element.Current.ControlType -ne [System.Windows.Automation.ControlType]::MenuItem) { return $false }
    # Chromium sometimes reports the underlying web document for an open HTML menu.
    # Require the menu item to be visible and the desktop point to belong to Chrome.
    $bounds = $Element.Current.BoundingRectangle
    return -not $Element.Current.IsOffscreen -and $bounds.Contains($Point) -and
        [FlowClipWindows]::PointBelongsTo([IntPtr]$Window.Current.NativeWindowHandle, [int]$Point.X, [int]$Point.Y)
}

function Set-Composer($Window, $Request) {
    $composer = Find-Named $Window 'What do you want to create?' 'Edit'
    Activate-JobWindow $Window
    $composer.SetFocus()
    if (-not (Test-JobControlFocus $Window $composer)) {
        [void](Click-VerifiedControl $Window $composer $Request)
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(3)
    while (-not (Test-JobControlFocus $Window $composer) -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 100
    }
    if (-not (Test-JobControlFocus $Window $composer)) {
        throw 'The verified Flow composer did not have keyboard focus.'
    }
    $before = [System.Windows.Forms.Clipboard]::GetDataObject()
    try {
        [System.Windows.Forms.Clipboard]::SetText([string]$Request.prompt)
        Confirm-RunInputAllowed $Request
        if (-not (Test-JobControlFocus $Window $composer)) {
            throw 'The verified Flow composer did not have keyboard focus.'
        }
        [System.Windows.Forms.SendKeys]::SendWait('^a^v')
        $deadline = [DateTime]::UtcNow.AddSeconds(3)
        do {
            if ((Read-Composer $Window) -ceq $Request.prompt) { return }
            Start-Sleep -Milliseconds 150
        } until ([DateTime]::UtcNow -ge $deadline)
        throw 'Flow did not confirm the complete prompt.'
    } finally {
        if ([System.Windows.Forms.Clipboard]::GetText() -ceq $Request.prompt) {
            if ($null -eq $before) {
                [System.Windows.Forms.Clipboard]::Clear()
            } else {
                [System.Windows.Forms.Clipboard]::SetDataObject($before, $true)
            }
        }
    }
}

function Set-ClipDuration($Window, $Request) {
    $expected = "$($Request.duration) Sec"
    $label = Find-Element $Window $automation::NameProperty $expected
    if ($null -ne $label -and -not $label.Current.IsOffscreen) { return }
    $slider = Find-Named $Window 'Length' 'Slider'
    $range = $slider.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
    $desired = $range.Current.Minimum + [int]$Request.duration - 3
    $range.SetValue($desired)
    Start-Sleep -Milliseconds 250
    $label = Find-Element $Window $automation::NameProperty $expected
    if ($null -ne $label -and -not $label.Current.IsOffscreen) { return }
    Activate-JobWindow $Window
    $slider.SetFocus()
    if (-not (Test-JobControlFocus $Window $slider)) {
        [void](Click-VerifiedControl $Window $slider $Request)
    }
    Confirm-RunInputAllowed $Request
    if (-not (Test-JobControlFocus $Window $slider)) { throw 'The Flow duration slider did not have focus.' }
    [System.Windows.Forms.SendKeys]::SendWait('{HOME}')
    for ($step = 3; $step -lt [int]$Request.duration; $step++) {
        if (-not (Test-JobControlFocus $Window $slider)) { throw 'Flow duration slider focus changed.' }
        Confirm-RunInputAllowed $Request
        [System.Windows.Forms.SendKeys]::SendWait('{RIGHT}')
    }
    $null = Wait-Named $Window $expected 'Text'
}

function Read-VideoCards($Window) {
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        $automation::NameProperty, 'Generated video thumbnail')
    @($Window.FindAll($descendants, $condition) | Where-Object { -not $_.Current.IsOffscreen })
}

function Get-CardIdentity($Card) {
    return $Card.GetRuntimeId() -join '.'
}

function Get-CardTitle($Card) {
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $node = $walker.GetParent($Card)
    for ($depth = 0; $depth -lt 6 -and $null -ne $node; $depth++) {
        if ($node.Current.ControlType -eq [System.Windows.Automation.ControlType]::Group -and
            $node.Current.Name -and $node.Current.Name -ne 'Generated video') {
            return $node.Current.Name
        }
        $node = $walker.GetParent($node)
    }
}

function Confirm-VideoBaseline($Window, $Expected) {
    $before = @($Expected | Where-Object { $_ })
    $cards = @(Read-VideoCards $Window)
    $current = @($cards | ForEach-Object { Get-CardIdentity $_ })
    if ($before.Count -ne $current.Count -or
        @($current | Where-Object { $_ -notin $before }).Count) {
        throw 'The verified Flow video list changed before Generate.'
    }
}

function Confirm-RunInputAllowed($Request, [switch]$NewSubmission) {
    if (-not $Request.controls -or -not (Test-Path -LiteralPath $Request.controls -PathType Container)) {
        throw 'The active job controls could not be verified.'
    }
    if ((Test-Path -LiteralPath (Join-Path $Request.controls 'stop')) -or
        (Test-Path -LiteralPath (Join-Path $Request.controls 'pause')) -or
        ($NewSubmission -and (Test-Path -LiteralPath (Join-Path $Request.controls 'finish')))) {
        throw 'Flow input was stopped by the owner.'
    }
}

function Find-JobFileDialogs($Window, [string]$Title) {
    $label = [System.Windows.Automation.PropertyCondition]::new($automation::NameProperty, $Title)
    $found = @($Window.FindAll($descendants, $label)) + @($root.FindAll($children, $label))
    $seen = [System.Collections.Generic.HashSet[string]]::new()
    foreach ($element in $found) {
        if ($element.Current.ControlType -ne [System.Windows.Automation.ControlType]::Window) { continue }
        $handle = [IntPtr]$element.Current.NativeWindowHandle
        $browser = [IntPtr]$Window.Current.NativeWindowHandle
        $owned = $handle -ne [IntPtr]::Zero -and (
            [FlowClipWindows]::GetWindow($handle, 4) -eq $browser -or
            [FlowClipWindows]::GetAncestor($handle, 3) -eq $browser
        )
        if (($owned -or (Test-WithinElement $element $Window)) -and
            $seen.Add(($element.GetRuntimeId() -join '.'))) { $element }
    }
}

function Find-JobSaveDialogs($Window) {
    Find-JobFileDialogs $Window 'Save As'
}

function Read-IngredientCount($Window) {
    $condition = [System.Windows.Automation.PropertyCondition]::new($automation::NameProperty, 'Ingredient')
    return @($Window.FindAll($descendants, $condition) | Where-Object {
        $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button -and -not $_.Current.IsOffscreen
    }).Count
}

function Upload-Reference($Window, $Request, [string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw 'The recorded reference image is missing.' }
    if (@(Find-JobFileDialogs $Window 'Open').Count) { throw 'A job-owned file picker is already open.' }
    Confirm-RunInputAllowed $Request
    Invoke-FlowControl (Wait-Named $Window 'Add media menu' 'Button')
    Invoke-FlowControl (Wait-Named $Window 'Upload' 'MenuItem')
    $deadline = [DateTime]::UtcNow.AddSeconds(10)
    $dialogs = @()
    do {
        $dialogs = @(Find-JobFileDialogs $Window 'Open')
        if ($dialogs.Count -eq 1) { break }
        Start-Sleep -Milliseconds 200
    } until ([DateTime]::UtcNow -ge $deadline)
    if ($dialogs.Count -ne 1) { throw 'Flow did not open one job-owned image picker.' }
    $dialog = $dialogs[0]
    $handle = [IntPtr]$dialog.Current.NativeWindowHandle
    $field = [FlowClipWindows]::FindDialogControl($handle, 1148, 'Edit')
    if ($field -eq [IntPtr]::Zero) {
        $field = [FlowClipWindows]::FindDialogControl($handle, 1001, 'Edit')
    }
    if ($field -eq [IntPtr]::Zero -or [FlowClipWindows]::GetForegroundWindow() -ne $handle) {
        throw 'The job-owned image picker did not expose its active filename field.'
    }
    Confirm-RunInputAllowed $Request
    [System.Windows.Forms.SendKeys]::SendWait('%n')
    if (-not [FlowClipWindows]::SaveFieldHasFocus($handle, $field)) {
        throw 'The verified image picker filename did not have focus.'
    }
    $clipboard = [System.Windows.Forms.Clipboard]::GetDataObject()
    try {
        [System.Windows.Forms.Clipboard]::SetText($Path)
        Confirm-RunInputAllowed $Request
        if (-not [FlowClipWindows]::SaveFieldHasFocus($handle, $field)) {
            throw 'The verified image picker filename lost focus.'
        }
        [System.Windows.Forms.SendKeys]::SendWait('^a^v')
        $deadline = [DateTime]::UtcNow.AddSeconds(3)
        while ([FlowClipWindows]::ReadFilename($field) -cne $Path -and [DateTime]::UtcNow -lt $deadline) {
            Start-Sleep -Milliseconds 100
        }
        if ([FlowClipWindows]::ReadFilename($field) -cne $Path -or
            -not [FlowClipWindows]::SaveFieldHasFocus($handle, $field)) {
            throw 'The image picker did not confirm the exact reference path.'
        }
        Confirm-RunInputAllowed $Request
        [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
    } finally {
        if ([System.Windows.Forms.Clipboard]::GetText() -ceq $Path) {
            if ($null -eq $clipboard) { [System.Windows.Forms.Clipboard]::Clear() }
            else { [System.Windows.Forms.Clipboard]::SetDataObject($clipboard, $true) }
        }
    }
}

function Add-Reference($Window, $Request, $Reference) {
    $name = [IO.Path]::GetFileName([string]$Reference.path)
    if (-not $Reference.uploaded) {
        if ($null -ne (Find-Element $Window $automation::NameProperty $name)) {
            throw "An unverified image named $name is already present in this project."
        }
        Upload-Reference $Window $Request $Reference.path
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    $preview = $null
    do {
        try {
            $tile = Find-Named $Window $name 'Group'
            $preview = Find-Named $tile "Tile displaying a user's image" 'Image'
        } catch {}
        if ($null -ne $preview) { break }
        Start-Sleep -Milliseconds 250
    } until ([DateTime]::UtcNow -ge $deadline)
    if ($null -eq $preview) { throw "Flow did not confirm that $name was uploaded and ready." }
    Assert-Project $Window $Request.project
    Activate-JobWindow $Window
    $previous = Read-IngredientCount $Window
    if (-not (Click-VerifiedControl $Window $preview $Request -RightClick)) {
        throw "Flow did not expose the verified image tile for $name."
    }
    Invoke-FlowControl (Wait-Named $Window 'Add to prompt' 'MenuItem')
    $deadline = [DateTime]::UtcNow.AddSeconds(5)
    do {
        if ((Read-IngredientCount $Window) -eq $previous + 1) { return }
        Start-Sleep -Milliseconds 150
    } until ([DateTime]::UtcNow -ge $deadline)
    throw "Flow did not confirm that $name was attached once."
}

function Save-JobDialog($Dialog, $Request, [string]$Path) {
    $filename = Find-Element $Dialog $automation::AutomationIdProperty '1001'
    $type = Find-Element $Dialog $automation::AutomationIdProperty 'FileTypeControlHost'
    if ($null -eq $filename -or $null -eq $type) {
        throw 'The job-owned Save As dialog did not expose its filename or format.'
    }
    $mp4 = $false
    $format = $null
    if ($type.TryGetCurrentPattern($valuePattern, [ref]$format)) {
        $mp4 = $format.Current.Value -match '^MP4 Video(?: \(\*\.mp4\))?$'
    }
    if (-not $mp4 -and $type.TryGetCurrentPattern([System.Windows.Automation.SelectionPattern]::Pattern, [ref]$format)) {
        $selected = @($format.Current.GetSelection())
        $mp4 = $selected.Count -eq 1 -and $selected[0].Current.Name -match '^MP4 Video(?: \(\*\.mp4\))?$'
    }
    if (-not $mp4) {
        foreach ($element in $type.FindAll($descendants, $any)) {
            $candidate = $null
            if ($element.Current.IsOffscreen) { continue }
            if ($element.Current.Name -match '^MP4 Video(?: \(\*\.mp4\))?$' -or
                ($element.TryGetCurrentPattern($valuePattern, [ref]$candidate) -and
                 $candidate.Current.Value -match '^MP4 Video(?: \(\*\.mp4\))?$')) {
                $mp4 = $true
                break
            }
        }
    }
    if (-not $mp4) {
        $mp4 = [FlowClipWindows]::ReadSaveFormat([IntPtr]$Dialog.Current.NativeWindowHandle) -match '^MP4 Video(?: \(\*\.mp4\))?$'
    }
    $reviewed = $Request.action -ceq 'save_existing' -and $Request.suggested_name -and
        $Request.reviewed_format -ceq 'MP4 Video'
    $field = $null
    $native = [IntPtr]::Zero
    if ($filename.TryGetCurrentPattern($valuePattern, [ref]$field)) {
        $original = $field.Current.Value
    } else {
        $native = [FlowClipWindows]::FindDialogControl([IntPtr]$Dialog.Current.NativeWindowHandle, 1001, 'Edit')
        if ($native -eq [IntPtr]::Zero) {
            throw 'Chrome did not expose the job-owned Save As filename for read-back.'
        }
        $original = [FlowClipWindows]::ReadFilename($native)
    }
    if ($Request.suggested_name -and $original -cne $Request.suggested_name) {
        throw 'The original Save As suggested filename changed.'
    }
    $matchingOriginal = $false
    if ($Request.action -ceq 'download' -and $Request.clip_title) {
        $stem = (([string]$Request.clip_title).Trim() -replace '[^\p{L}\p{N}]+', '_').Trim('_')
        $matchingOriginal = $stem -and $original -match ('^' + [regex]::Escape($stem) + '_[a-f0-9]{8}(?:\.mp4)?$')
    }
    if (-not $mp4 -and -not $reviewed -and -not $matchingOriginal) {
        throw 'The job-owned Save As dialog could not be tied to the original MP4.'
    }
    if (-not $original.Trim() -or (Test-Path -LiteralPath $Path)) {
        throw 'The proposed filename or destination requires review.'
    }
    if ($native -ne [IntPtr]::Zero) {
        $dialogHandle = [IntPtr]$Dialog.Current.NativeWindowHandle
        if ([FlowClipWindows]::GetForegroundWindow() -ne $dialogHandle) {
            [void][FlowClipWindows]::SetForegroundWindow($dialogHandle)
        }
        if ([FlowClipWindows]::GetForegroundWindow() -ne $dialogHandle) {
            throw 'The verified Save As dialog could not be brought to the foreground.'
        }
        Confirm-RunInputAllowed $Request
        [System.Windows.Forms.SendKeys]::SendWait('%n')
        if (-not [FlowClipWindows]::SaveFieldHasFocus($dialogHandle, $native)) {
            throw 'The verified Save As file name did not have focus.'
        }
        $clipboard = [System.Windows.Forms.Clipboard]::GetDataObject()
        try {
            [System.Windows.Forms.Clipboard]::SetText($Path)
            if (-not [FlowClipWindows]::SaveFieldHasFocus($dialogHandle, $native)) {
                throw 'The verified Save As filename lost focus before entry.'
            }
            Confirm-RunInputAllowed $Request
            [System.Windows.Forms.SendKeys]::SendWait('^a^v')
            $deadline = [DateTime]::UtcNow.AddSeconds(3)
            while ([FlowClipWindows]::ReadFilename($native) -cne $Path -and [DateTime]::UtcNow -lt $deadline) {
                Start-Sleep -Milliseconds 100
            }
        } finally {
            if ([System.Windows.Forms.Clipboard]::GetText() -ceq $Path) {
                if ($null -eq $clipboard) { [System.Windows.Forms.Clipboard]::Clear() }
                else { [System.Windows.Forms.Clipboard]::SetDataObject($clipboard, $true) }
            }
        }
        if ([FlowClipWindows]::ReadFilename($native) -cne $Path -or
            -not [FlowClipWindows]::SaveFieldHasFocus($dialogHandle, $native)) {
            throw 'The numbered Save As path could not be verified.'
        }
        if (Test-Path -LiteralPath $Path) { throw 'The numbered MP4 already exists.' }
        Confirm-RunInputAllowed $Request
        [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
        return
    } else {
        $field.SetValue($Path)
        if ($field.Current.Value -cne $Path) { throw 'The numbered Save As path changed.' }
    }
    Confirm-RunInputAllowed $Request
    $button = $null
    try { $button = Find-Named $Dialog 'Save' 'Button' } catch {}
    if ($null -ne $button) {
        Invoke-FlowControl $button
    } elseif (-not [FlowClipWindows]::ClickSave([IntPtr]$Dialog.Current.NativeWindowHandle)) {
        throw 'The verified Save As dialog did not expose its Save button.'
    }
}

if ($WindowHandle) {
    $window = $automation::FromHandle([IntPtr]$WindowHandle)
    $badge = Find-Element $window $automation::AutomationIdProperty 'view_1018'
    if ($null -eq $badge -or $badge.Current.Name -cne $DisplayName) {
        throw 'The job-owned Chrome window no longer shows the selected profile.'
    }
    $request = Get-Content -LiteralPath $CommandPath -Encoding UTF8 -Raw | ConvertFrom-Json
    Confirm-RunInputAllowed $request
    switch ($request.action) {
        'new_project' {
            if ((Read-FlowUrl $window) -notmatch '^https://flow\.google\.com/?(?:\?[^#]*)?$') {
                throw 'Open the verified Flow homepage before creating a project.'
            }
            Invoke-FlowControl (Find-Named $window 'New project' 'Button')
            $deadline = [DateTime]::UtcNow.AddSeconds(20)
            do {
                $url = Read-FlowUrl $window
                if ($url -match '^https://flow\.google\.com/project/[a-f0-9-]{36}$') {
                    @{ project = $url } | ConvertTo-Json -Compress
                    exit 0
                }
                Start-Sleep -Milliseconds 300
            } until ([DateTime]::UtcNow -ge $deadline)
            throw 'Flow project creation was not verified. Check the original window before retrying.'
        }
        'balance' {
            Assert-Project $window $request.project
            Activate-JobWindow $window
            $panel = Find-AccountPanel $window
            if ($null -eq $panel) {
                Invoke-FlowControl (Wait-Named $window 'Account details' 'Button')
            }
            $deadline = [DateTime]::UtcNow.AddSeconds(8)
            $balances = @()
            $accountVerified = $false
            do {
                $panel = Find-AccountPanel $window
                if ($null -ne $panel) {
                    $account = Find-Element $panel $automation::NameProperty $DisplayName
                    if ($null -eq $account -or $account.Current.IsOffscreen) {
                        throw 'The Flow account name did not match the selected Chrome profile.'
                    }
                    $accountVerified = $true
                    $balances = @(Read-CreditLabels $panel '^\s*(\d+)\s+Google\s+Flow\s+credits?\s*$')
                    if ($balances.Count -eq 0) {
                        # Some Chromium providers place projected dialog children next to
                        # the account dialog. Require the dialog and account independently.
                        $balances = @(Read-CreditLabels $window '^\s*(\d+)\s+Google\s+Flow\s+credits?\s*$' -VisibleOnly)
                    }
                    if ($balances.Count -eq 1) { break }
                }
                Start-Sleep -Milliseconds 250
            } until ([DateTime]::UtcNow -ge $deadline)
            if (-not $accountVerified) { throw 'Chrome did not expose the opened Flow account panel.' }
            if ($balances.Count -ne 1) { throw 'The verified Flow account panel did not expose a unique live balance.' }
            Invoke-FlowControl (Find-Named $window 'Close account panel' 'Button')
            @{ balance = $balances[0] } | ConvertTo-Json -Compress
            exit 0
        }
        'prepare_shot' {
            Assert-Project $window $request.project
            $before = @(Read-VideoCards $window)
            if ($before.Count -ne [int]$request.previous_count) {
                throw 'The project video list does not match the completed shots in the job record.'
            }
            $clear = Find-Element $window $automation::NameProperty 'Clear prompt'
            if ($null -ne $clear -and -not $clear.Current.IsOffscreen -and $clear.Current.IsEnabled) {
                Invoke-FlowControl $clear
                if ((Read-IngredientCount $window) -ne 0) {
                    throw 'Flow did not clear the previous shot prompt and reference images.'
                }
            } elseif ((Read-IngredientCount $window) -ne 0) {
                throw 'Flow did not expose a safe way to clear the previous reference images.'
            }
            $references = @($request.references | Where-Object { $_ })
            foreach ($reference in $references) { Add-Reference $window $request $reference }
            Set-Composer $window $request
            $videoGroup = Find-Element $window $automation::NameProperty 'Mode'
            if ($null -eq $videoGroup -or $videoGroup.Current.IsOffscreen) {
                Invoke-FlowControl (Find-Named $window 'Settings trigger' 'Button')
            }
            Select-FlowChoice $window 'Video'
            Invoke-FlowControl (Wait-Named $window 'Select model family' 'Button')
            Invoke-FlowControl (Wait-Named $window $request.model 'MenuItem')
            if ($references.Count) { Select-FlowChoice $window 'Ingredients' }
            try { Select-FlowChoice $window $request.ratio } catch {
                Invoke-FlowControl (Find-Named $window "Aspect ratio: $($request.ratio)" 'Button')
                Select-FlowChoice $window $request.ratio
            }
            if ($request.model -eq 'Omni 1.2 Flash') {
                if ($request.resolution -eq '360p') {
                    Select-FlowChoice $window '360p 360p generates faster at lower resolution'
                } else {
                    Select-FlowChoice $window '720p'
                }
                Set-ClipDuration $window $request
            }
            Select-FlowChoice $window 'x1'
            if ((Read-IngredientCount $window) -ne $references.Count) {
                throw 'Flow changed the reference count after applying clip settings.'
            }
            $ids = @($before | ForEach-Object { Get-CardIdentity $_ })
            Confirm-VideoBaseline $window $ids
            @{ cost = (Read-Cost $window); videos = $ids } | ConvertTo-Json -Compress
            exit 0
        }
        'generate' {
            Assert-Project $window $request.project
            Confirm-VideoBaseline $window $request.videos
            if ((Read-Composer $window) -cne $request.prompt -or (Read-Cost $window) -ne $request.cost -or
                (Read-IngredientCount $window) -ne [int]$request.reference_count) {
                throw 'The verified prompt or clip cost changed before Generate.'
            }
            Confirm-RunInputAllowed $request -NewSubmission
            Invoke-FlowControl (Find-Named $window 'Start generation' 'Button')
            @{ requested = $true } | ConvertTo-Json -Compress
            exit 0
        }
        'locate_video' {
            Assert-Project $window $request.project
            $cards = @(Read-VideoCards $window)
            $previous = @($request.videos | Where-Object { $_ })
            $current = @($cards | ForEach-Object { Get-CardIdentity $_ })
            if (@($previous | Where-Object { $_ -notin $current }).Count) {
                $knownTitles = @($request.previous_titles | Where-Object { $_ })
                if ($knownTitles.Count -ne $previous.Count -or
                    @($knownTitles | Select-Object -Unique).Count -ne $knownTitles.Count) {
                    throw 'The project card identities changed and the earlier videos cannot be separated.'
                }
                foreach ($known in $knownTitles) {
                    try {
                        $null = Find-Named $window $known 'Group'
                    } catch {
                        throw 'An earlier Flow video is missing or ambiguous. Review the outstanding shot.'
                    }
                }
                $cards = @($cards | Where-Object { (Get-CardTitle $_) -cnotin $knownTitles })
            } else {
                $cards = @($cards | Where-Object { (Get-CardIdentity $_) -notin $previous })
            }
            if ($cards.Count -eq 0) { @{ waiting = $true } | ConvertTo-Json -Compress; exit 0 }
            if ($cards.Count -ne 1) { throw 'More than one video could match the outstanding generation.' }
            $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
            $parent = $walker.GetParent($cards[0])
            $open = $null
            for ($level = 0; $level -lt 4 -and $null -ne $parent; $level++) {
                if ($parent.Current.ControlType -eq [System.Windows.Automation.ControlType]::Group -and
                    $parent.Current.Name) {
                    try { $open = Find-Named $parent $parent.Current.Name 'Button' } catch {}
                    if ($null -ne $open) { break }
                }
                $parent = $walker.GetParent($parent)
            }
            if ($null -ne $open) {
                Invoke-FlowControl $open
            } else {
                Activate-JobWindow $window
                if (-not (Click-VerifiedControl $window $cards[0] $request)) {
                    throw 'The unique generated card did not expose a verified player control.'
                }
            }
            $deadline = [DateTime]::UtcNow.AddSeconds(12)
            do {
                $url = Read-FlowUrl $window
                if ($url.StartsWith("$($request.project)/edit/") -and $url -match '/edit/([a-f0-9-]{36})$') {
                    $id = $Matches[1]
                    if ($id -in @($request.known_ids)) {
                        throw 'Flow opened an earlier clip instead of the outstanding shot.'
                    }
                    try {
                        $null = Find-Named $window 'Play' 'Button'
                        $expected = '00:{0:D2}:00' -f [int]$request.duration
                        $null = Find-Named $window $expected 'Text'
                        $null = Find-Named $window $request.prompt 'Text'
                        $heading = Find-Element $window $automation::NameProperty 'Editable text'
                        $title = $null
                        if ($null -ne $heading) {
                            $titleValue = $null
                            if ($heading.TryGetCurrentPattern($valuePattern, [ref]$titleValue)) {
                                $title = $titleValue.Current.Value
                            }
                        }
                        @{ video = $id; editor = $url; clip_title = $title } | ConvertTo-Json -Compress
                        exit 0
                    } catch {}
                }
                Start-Sleep -Milliseconds 250
            } until ([DateTime]::UtcNow -ge $deadline)
            throw 'The exact video player, duration or prompt was not verified.'
        }
        'return_to_project' {
            Assert-Project $window $request.editor
            if (-not $request.editor.StartsWith("$($request.project)/edit/")) {
                throw 'The clip editor and recorded Flow project do not match.'
            }
            Open-Address $window $request.project
            $deadline = [DateTime]::UtcNow.AddSeconds(15)
            do {
                if ((Read-FlowUrl $window) -ceq $request.project -and
                    @(Read-VideoCards $window).Count -eq [int]$request.previous_count) {
                    @{ returned = $true } | ConvertTo-Json -Compress
                    exit 0
                }
                Start-Sleep -Milliseconds 300
            } until ([DateTime]::UtcNow -ge $deadline)
            throw 'The recorded Flow project did not reopen with the expected completed clips.'
        }
        'download' {
            Assert-Project $window $request.editor
            Activate-JobWindow $window
            $path = [IO.Path]::GetFullPath([string]$request.output)
            if (Test-Path -LiteralPath $path) { throw 'The numbered MP4 already exists.' }
            $existingDialogs = @(Find-JobSaveDialogs $window)
            if ($existingDialogs.Count) { throw 'The original job window already owns a Save As dialog.' }
            $permissionUrl = 'chrome://settings/content/automaticDownloads'
            Open-Address $window $permissionUrl
            $deadline = [DateTime]::UtcNow.AddSeconds(10)
            $verifiedPermission = $false
            do {
                if ((Read-Address $window) -eq $permissionUrl) {
                    try {
                        $ask = Find-Named $window 'Sites can ask to automatically download multiple files' 'RadioButton'
                        $empty = [System.Windows.Automation.PropertyCondition]::new($automation::NameProperty, 'No sites added')
                        if ((Read-Selection $ask) -and @($window.FindAll($descendants, $empty)).Count -eq 2) {
                            $verifiedPermission = $true
                            break
                        }
                    } catch {}
                }
                Start-Sleep -Milliseconds 250
            } until ([DateTime]::UtcNow -ge $deadline)
            if (-not $verifiedPermission) { throw 'Automatic downloads permission for Flow requires review.' }
            Open-Address $window $request.editor
            $deadline = [DateTime]::UtcNow.AddSeconds(15)
            $download = $null
            do {
                $address = Read-Address $window
                if ($address -eq $request.editor -or "https://$address" -eq $request.editor) {
                    try {
                        $null = Find-Named $window 'Play' 'Button'
                        $download = Find-Named $window 'Download media' 'Button'
                    } catch {}
                }
                if ($null -ne $download) { break }
                Start-Sleep -Milliseconds 250
            } until ([DateTime]::UtcNow -ge $deadline)
            if ($null -eq $download) { throw 'The original playable clip could not be reopened.' }
            Invoke-FlowControl $download
            $original = Wait-Named $window "$($request.resolution) Original size"
            Confirm-RunInputAllowed $request
            Invoke-FlowControl $original
            $deadline = [DateTime]::UtcNow.AddSeconds(40)
            do {
                $dialogs = @(Find-JobSaveDialogs $window)
                if ($dialogs.Count -gt 1) { throw 'More than one job-owned Save As dialog appeared.' }
                if ($dialogs.Count -eq 1) {
                    Save-JobDialog $dialogs[0] $request $path
                    @{ permission = 'Ask (default), no exceptions'; saved = $true } | ConvertTo-Json -Compress
                    exit 0
                }
                Start-Sleep -Milliseconds 300
            } until ([DateTime]::UtcNow -ge $deadline)
            throw 'The matching Save As dialog did not appear. Check the original transfer before retrying.'
        }
        'save_existing' {
            Assert-Project $window $request.editor
            if (-not $request.suggested_name) { throw 'Provide the independently verified transfer name.' }
            $dialogs = @(Find-JobSaveDialogs $window)
            if ($dialogs.Count -ne 1) { throw 'The original Flow Save As dialog could not be uniquely verified.' }
            Save-JobDialog $dialogs[0] $request ([IO.Path]::GetFullPath([string]$request.output))
            @{ saved = $true } | ConvertTo-Json -Compress
            exit 0
        }
        default { throw 'Unrecognized Flow automation command.' }
    }
}

$existing = @($root.FindAll($children, $any) | ForEach-Object { $_.Current.NativeWindowHandle })
& $Chrome "--profile-directory=$Directory" '--new-window' 'chrome://settings/downloads'
$deadline = [DateTime]::UtcNow.AddSeconds(15)
$matches = @()
do {
    $matches = @($root.FindAll($children, $any) | Where-Object {
        $_.Current.ClassName -eq 'Chrome_WidgetWin_1' -and
        $_.Current.NativeWindowHandle -notin $existing -and
        (Find-Element $_ $automation::AutomationIdProperty 'view_1018').Current.Name -ceq $DisplayName
    })
    if ($matches.Count -eq 0) { Start-Sleep -Milliseconds 300 }
} until ($matches.Count -gt 0 -or [DateTime]::UtcNow -ge $deadline)
if ($matches.Count -ne 1) {
    throw 'Chrome did not expose one new window belonging to the selected profile.'
}
$window = $matches[0]
$badge = Find-Element $window $automation::AutomationIdProperty 'view_1018'
if ($null -eq $badge -or $badge.Current.Name -cne $DisplayName) {
    throw 'Chrome did not display the selected profile on the verified window.'
}
if (-not (Test-DownloadsPage $window)) {
    Open-Address $window 'chrome://settings/downloads'
}
$deadline = [DateTime]::UtcNow.AddSeconds(10)
$setting = $null
do {
    if (Test-DownloadsPage $window) {
        $setting = Find-DownloadPrompt $window
    }
    if ($null -eq $setting) { Start-Sleep -Milliseconds 300 }
} until ($null -ne $setting -or [DateTime]::UtcNow -ge $deadline)
if ($null -eq $setting) {
    throw 'The verified Chrome downloads page did not expose the download prompt control.'
}
if (-not $setting.Current.IsEnabled) {
    throw 'Chrome download prompt setting is disabled or managed.'
}
if (-not (Read-DownloadPrompt $setting)) {
    $toggle = $null
    if (-not $setting.TryGetCurrentPattern($togglePattern, [ref]$toggle)) {
        throw 'Chrome did not expose a verified way to toggle the download prompt.'
    }
    $toggle.Toggle()
    $deadline = [DateTime]::UtcNow.AddSeconds(3)
    do {
        $setting = Find-DownloadPrompt $window
        if ($null -ne $setting -and (Read-DownloadPrompt $setting)) { break }
        Start-Sleep -Milliseconds 100
    } until ([DateTime]::UtcNow -ge $deadline)
}
if (-not (Test-DownloadsPage $window) -or $null -eq $setting -or -not (Read-DownloadPrompt $setting)) {
    throw 'Chrome download prompt setting could not be verified as on.'
}

Open-Address $window 'https://flow.google.com/'
$deadline = [DateTime]::UtcNow.AddSeconds(15)
do {
    $url = Read-Address $window
    if ($url -match '^(https://)?flow\.google\.com(?:/|$)') {
        $page = Find-Element $window $automation::NameProperty 'New project'
        if ($null -ne $page -and $page.Current.IsEnabled) {
            Write-Output ("FlowClipWindow={0}" -f $window.Current.NativeWindowHandle)
            exit 0
        }
    }
    Start-Sleep -Milliseconds 300
} until ([DateTime]::UtcNow -ge $deadline)
throw 'Flow home could not be verified in the selected Chrome window.'
