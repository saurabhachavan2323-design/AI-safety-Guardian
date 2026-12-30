"""Dark Tkinter GUI for the C Print Spooler backend. Python 3.10+ recommended."""
import os
import subprocess
import sys
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
BACKEND = BASE_DIR / ("spooler_backend.exe" if os.name == "nt" else "spooler_backend")
BG = "#0b1120"
PANEL = "#111c30"
PANEL2 = "#17243b"
BORDER = "#263650"
TEXT = "#e5edf8"
MUTED = "#91a4bf"
BLUE = "#4f8cff"
GREEN = "#27c58b"
RED = "#f36b75"
AMBER = "#f5b84b"

class Backend:
    def __init__(self):
        if not BACKEND.exists():
            raise FileNotFoundError(f"C backend not found: {BACKEND}\nRun build.bat first.")
        self.proc = subprocess.Popen([str(BACKEND)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1)

    def request(self, command):
        if self.proc.poll() is not None:
            raise RuntimeError("The C backend has stopped. Close and reopen the GUI.")
        self.proc.stdin.write(command.replace("\n", " ") + "\n")
        self.proc.stdin.flush()
        rows = []
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("The C backend closed its output unexpectedly.")
            line = line.rstrip("\r\n")
            if line == "END":
                return rows
            rows.append(line)

    def close(self):
        if self.proc.poll() is None:
            try:
                self.request("QUIT")
            except Exception:
                pass
            try:
                self.proc.wait(timeout=1)
            except Exception:
                self.proc.kill()

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Print Spooler & Document Queue Manager")
        self.geometry("1180x780")
        self.minsize(1000, 680)
        self.configure(bg=BG)
        self.backend = Backend()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._setup_style()
        self._build_shell()
        self.refresh_all()

    def _setup_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Panel.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Title.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 21, "bold"))
        style.configure("SubTitle.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 10))
        style.configure("CardValue.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 22, "bold"))
        style.configure("CardTitle.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL2, foreground=MUTED, padding=(16, 10), font=("Segoe UI", 10, "bold"))
        style.map("TNotebook.Tab", background=[("selected", BLUE)], foreground=[("selected", "#ffffff")])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                        rowheight=31, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", background=PANEL2, foreground=TEXT, relief="flat", padding=8,
                        font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", "#244778")], foreground=[("selected", "#ffffff")])
        style.configure("TEntry", fieldbackground=PANEL2, foreground=TEXT, insertcolor=TEXT, padding=7)
        style.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2, foreground=TEXT, padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL2)], foreground=[("readonly", TEXT)])
        style.configure("TSpinbox", fieldbackground=PANEL2, foreground=TEXT, arrowcolor=TEXT, padding=6)

    def _build_shell(self):
        header = tk.Frame(self, bg=BG, padx=24, pady=18)
        header.pack(fill="x")
        icon = tk.Label(header, text="▤", bg="#18345c", fg="#8dbbff", font=("Segoe UI Symbol", 25, "bold"), width=3, height=1)
        icon.pack(side="left", padx=(0, 14))
        titlebox = tk.Frame(header, bg=BG); titlebox.pack(side="left", fill="x", expand=True)
        tk.Label(titlebox, text="Print Spooler Manager", bg=BG, fg=TEXT, font=("Segoe UI", 21, "bold")).pack(anchor="w")
        tk.Label(titlebox, text="Document queue • memory allocation • scheduling • disk directory", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(3, 0))
        self.status_badge = tk.Label(header, text="● CONNECTED", bg="#10382f", fg=GREEN, font=("Segoe UI", 9, "bold"), padx=12, pady=7)
        self.status_badge.pack(side="right", anchor="n")
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=22, pady=(0, 14))
        self.dashboard_tab = ttk.Frame(self.notebook); self.jobs_tab = ttk.Frame(self.notebook)
        self.memory_tab = ttk.Frame(self.notebook); self.scheduling_tab = ttk.Frame(self.notebook); self.files_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.dashboard_tab, text="  Overview  ")
        self.notebook.add(self.jobs_tab, text="  Print Jobs  ")
        self.notebook.add(self.memory_tab, text="  Memory & Disk  ")
        self.notebook.add(self.scheduling_tab, text="  Scheduling  ")
        self.notebook.add(self.files_tab, text="  File Directory  ")
        self._build_dashboard(); self._build_jobs(); self._build_memory(); self._build_scheduling(); self._build_files()
        self.footer = tk.Label(self, text="READY  •  C backend active  •  Simulated printer: LaserJet-Sim-01", bg="#080d18", fg=MUTED, anchor="w", padx=24, pady=8, font=("Segoe UI", 9))
        self.footer.pack(fill="x", side="bottom")

    def card(self, parent, title, value="—", accent=BLUE):
        frame = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=16, pady=14)
        tk.Frame(frame, bg=accent, width=4).pack(side="left", fill="y", padx=(0, 13))
        body = tk.Frame(frame, bg=PANEL); body.pack(side="left", fill="both", expand=True)
        tk.Label(body, text=title.upper(), bg=PANEL, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        val = tk.Label(body, text=value, bg=PANEL, fg=TEXT, font=("Segoe UI", 22, "bold")); val.pack(anchor="w", pady=(5, 0))
        return frame, val

    def button(self, parent, text, command, color=BLUE):
        return tk.Button(parent, text=text, command=command, bg=color, fg="#ffffff", activebackground=color,
                         activeforeground="#ffffff", relief="flat", bd=0, padx=13, pady=9,
                         font=("Segoe UI", 9, "bold"), cursor="hand2")

    def section(self, parent, title, subtitle=None):
        box = tk.Frame(parent, bg=BG); box.pack(fill="x", padx=18, pady=(16, 10))
        tk.Label(box, text=title, bg=BG, fg=TEXT, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        if subtitle: tk.Label(box, text=subtitle, bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(3, 0))
        return box

    def _build_dashboard(self):
        self.section(self.dashboard_tab, "System overview", "Live metrics from the C spooler backend")
        cards = tk.Frame(self.dashboard_tab, bg=BG); cards.pack(fill="x", padx=18, pady=(0, 12))
        self.card_values = {}
        for i, (key, label, accent) in enumerate([("queued", "Queued jobs", BLUE), ("printing", "Printing", AMBER), ("done", "Completed", GREEN), ("memory", "Spool memory", "#9b8cff")]):
            card, value = self.card(cards, label, "0", accent); card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0)); cards.columnconfigure(i, weight=1); self.card_values[key] = value
        row = tk.Frame(self.dashboard_tab, bg=BG); row.pack(fill="both", expand=True, padx=18, pady=(0, 18))
        left = tk.Frame(row, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=18, pady=17); left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        right = tk.Frame(row, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=18, pady=17); right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        tk.Label(left, text="PRINTER STATUS", bg=PANEL, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.printer_status = tk.Label(left, text="READY", bg=PANEL, fg=GREEN, font=("Segoe UI", 25, "bold")); self.printer_status.pack(anchor="w", pady=(8, 3))
        for line in ["LaserJet-Sim-01", "Laser monochrome • 20 pages/min", "Connection: USB / Network Port 9100"]:
            tk.Label(left, text=line, bg=PANEL, fg=TEXT if line.startswith("LaserJet") else MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=2)
        tk.Label(right, text="I/O MANAGEMENT COMPONENTS", bg=PANEL, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 8))
        components = ["01  Print spooler service / daemon", "02  Print queue and job scheduler", "03  Printer device driver", "04  Device controller and printer port", "05  Interrupt handler", "06  DMA memory-to-printer transfer", "07  Spool buffer and spool disk files", "08  File system / directory manager"]
        for item in components: tk.Label(right, text=item, bg=PANEL, fg=TEXT, font=("Segoe UI", 9)).pack(anchor="w", pady=3)
        actions = tk.Frame(self.dashboard_tab, bg=BG); actions.pack(fill="x", padx=18, pady=(0, 15))
        self.button(actions, "+ Submit print job", lambda: self.notebook.select(self.jobs_tab)).pack(side="left", padx=(0, 8))
        self.button(actions, "↻ Refresh dashboard", self.refresh_all, PANEL2).pack(side="left")

    def _tree(self, parent, columns, headings, widths=None):
        wrap = tk.Frame(parent, bg=PANEL); wrap.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        tree = ttk.Treeview(wrap, columns=columns, show="headings", selectmode="browse")
        for i, col in enumerate(columns):
            tree.heading(col, text=headings[i]); tree.column(col, width=(widths[i] if widths else 100), anchor="w", stretch=True)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview); tree.configure(yscrollcommand=vs.set)
        tree.pack(side="left", fill="both", expand=True); vs.pack(side="right", fill="y")
        return tree

    def _build_jobs(self):
        self.section(self.jobs_tab, "Print job management", "Submit documents, cancel queued jobs, and inspect process states")
        form = tk.Frame(self.jobs_tab, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12); form.pack(fill="x", padx=18, pady=(0, 12))
        self.name_var=tk.StringVar(); self.sender_var=tk.StringVar(); self.size_var=tk.StringVar(value="10"); self.priority_var=tk.StringVar(value="5")
        fields=[("Document name",self.name_var,24), ("Sender",self.sender_var,18), ("Size (KB)",self.size_var,10)]
        for label,var,width in fields:
            cell=tk.Frame(form,bg=PANEL);cell.pack(side="left",padx=(0,12));tk.Label(cell,text=label,bg=PANEL,fg=MUTED,font=("Segoe UI",8,"bold")).pack(anchor="w",pady=(0,5));ttk.Entry(cell,textvariable=var,width=width).pack()
        cell=tk.Frame(form,bg=PANEL);cell.pack(side="left",padx=(0,12));tk.Label(cell,text="Priority",bg=PANEL,fg=MUTED,font=("Segoe UI",8,"bold")).pack(anchor="w",pady=(0,5));ttk.Combobox(cell,textvariable=self.priority_var,values=["1","2","3","4","5"],state="readonly",width=7).pack()
        self.button(form,"Submit job",self.submit_job).pack(side="left",anchor="s",pady=(18,0))
        actions=tk.Frame(self.jobs_tab,bg=BG);actions.pack(fill="x",padx=18,pady=(0,10))
        self.button(actions,"Cancel selected PID",self.cancel_selected,RED).pack(side="left",padx=(0,8));self.button(actions,"View all jobs",self.refresh_jobs,PANEL2).pack(side="left")
        self.jobs_tree=self._tree(self.jobs_tab,("pid","document","sender","size","priority","state"),("PID","Document","Sender","Size (KB)","Priority","State"),(75,220,160,100,90,130))

    def _build_memory(self):
        self.section(self.memory_tab,"Memory and disk allocation","Spool buffer uses first-fit allocation; completed jobs can be evicted by LRU")
        panel=tk.Frame(self.memory_tab,bg=PANEL,highlightbackground=BORDER,highlightthickness=1,padx=16,pady=14);panel.pack(fill="x",padx=18,pady=(0,12))
        tk.Label(panel,text="SPOOL BUFFER MAP  •  each character represents 1 KB",bg=PANEL,fg=MUTED,font=("Segoe UI",9,"bold")).pack(anchor="w")
        self.spool_map=tk.Label(panel,text="."*100,bg=PANEL,fg=GREEN,font=("Consolas",10),anchor="w",justify="left",wraplength=1000);self.spool_map.pack(fill="x",pady=(9,4))
        self.spool_map_info=tk.Label(panel,text="0 / 100 KB used",bg=PANEL,fg=TEXT,font=("Segoe UI",9));self.spool_map_info.pack(anchor="w")
        actions=tk.Frame(self.memory_tab,bg=BG);actions.pack(fill="x",padx=18,pady=(0,10))
        self.button(actions,"Refresh memory map",self.refresh_memory,PANEL2).pack(side="left",padx=(0,8));self.button(actions,"Access job (update LRU)",self.access_job).pack(side="left",padx=(0,8));self.button(actions,"Evict LRU completed job",self.evict_job,RED).pack(side="left")
        self.section(self.memory_tab,"Jobs currently in spool memory")
        self.spool_tree=self._tree(self.memory_tab,("pid","document","start","size","state","last"),("PID","Document","Start KB","Size KB","State","LRU timestamp"),(80,250,120,120,150,150))
        diskpanel=tk.Frame(self.memory_tab,bg=PANEL,highlightbackground=BORDER,highlightthickness=1,padx=16,pady=12);diskpanel.pack(fill="x",padx=18,pady=(0,16))
        tk.Label(diskpanel,text="SPOOL DISK MAP  •  # allocated / . free",bg=PANEL,fg=MUTED,font=("Segoe UI",9,"bold")).pack(anchor="w")
        self.disk_map=tk.Label(diskpanel,text="."*100,bg=PANEL,fg=AMBER,font=("Consolas",10),anchor="w",justify="left",wraplength=1000);self.disk_map.pack(fill="x",pady=(8,3))
        self.disk_map_info=tk.Label(diskpanel,text="0 / 100 blocks used",bg=PANEL,fg=TEXT,font=("Segoe UI",9));self.disk_map_info.pack(anchor="w")

    def _build_scheduling(self):
        self.section(self.scheduling_tab,"Scheduling and deadlock detection","Run SJF or priority scheduling on queued jobs; deadlock demo uses printer and paper-tray resources")
        actions=tk.Frame(self.scheduling_tab,bg=BG);actions.pack(fill="x",padx=18,pady=(0,12))
        self.button(actions,"Run SJF (shortest document first)",lambda:self.run_schedule("SJF")).pack(side="left",padx=(0,8))
        self.button(actions,"Run priority scheduling",lambda:self.run_schedule("PRIORITY"),"#6656c9").pack(side="left",padx=(0,8))
        self.button(actions,"Detect / recover deadlock",self.run_deadlock,AMBER).pack(side="left")
        panel=tk.Frame(self.scheduling_tab,bg=PANEL,highlightbackground=BORDER,highlightthickness=1);panel.pack(fill="both",expand=True,padx=18,pady=(0,16))
        tk.Label(panel,text="EXECUTION LOG",bg=PANEL,fg=MUTED,font=("Segoe UI",9,"bold")).pack(anchor="w",padx=14,pady=(12,6))
        self.log=tk.Text(panel,bg="#080d18",fg=TEXT,insertbackground=TEXT,relief="flat",wrap="word",font=("Consolas",10),padx=12,pady=10)
        self.log.pack(fill="both",expand=True,padx=12,pady=(0,12));self.log.configure(state="disabled")

    def _build_files(self):
        self.section(self.files_tab,"Spooled file directory","Contiguous disk allocation • files remain protected while a job is queued or printing")
        actions=tk.Frame(self.files_tab,bg=BG);actions.pack(fill="x",padx=18,pady=(0,10))
        self.button(actions,"Refresh directory",self.refresh_files,PANEL2).pack(side="left",padx=(0,8));self.button(actions,"Search by PID",self.search_file).pack(side="left",padx=(0,8));self.button(actions,"Delete selected file",self.delete_file,RED).pack(side="left")
        self.files_tree=self._tree(self.files_tab,("file","pid","start","length","owner","size"),("File name","PID","Start block","Length (blocks)","Owner","Size (KB)"),(240,90,120,140,180,100))

    def _call(self, command):
        try: return self.backend.request(command)
        except Exception as exc:
            messagebox.showerror("Backend error",str(exc)); return ["ERR|"+str(exc)]

    def refresh_all(self): self.refresh_dashboard(); self.refresh_jobs(); self.refresh_memory(); self.refresh_files()
    def refresh_dashboard(self):
        rows=self._call("DASH")
        for row in rows:
            p=row.split("|")
            if p[0]=="DASH" and len(p)>=8:
                _,osname,status,q,printing,done,mem,disk=p
                self.card_values["queued"].configure(text=q);self.card_values["printing"].configure(text=printing);self.card_values["done"].configure(text=done);self.card_values["memory"].configure(text=f"{mem} / 100 KB")
                self.printer_status.configure(text=status,fg=AMBER if status=="BUSY" else GREEN)
                self.footer.configure(text=f"READY  •  {osname}  •  Printer: LaserJet-Sim-01  •  Disk blocks used: {disk}/100")
    def refresh_jobs(self):
        rows=self._call("LIST");self.jobs_tree.delete(*self.jobs_tree.get_children())
        for row in rows:
            p=row.split("|")
            if p[0]=="JOB" and len(p)>=13:self.jobs_tree.insert("","end",values=(p[1],p[2],p[3],p[4],p[5],p[6]))
    def submit_job(self):
        name=self.name_var.get().strip();sender=self.sender_var.get().strip()
        if not name or not sender: messagebox.showwarning("Missing information","Enter both document name and sender.");return
        if any(c in name+sender for c in "|\r\n"): messagebox.showwarning("Invalid text","Names cannot contain a vertical bar or newline.");return
        try:size=int(self.size_var.get());priority=int(self.priority_var.get())
        except ValueError:messagebox.showwarning("Invalid input","Size and priority must be numbers.");return
        rows=self._call(f"SUBMIT|{name}|{sender}|{size}|{priority}");self.show_response(rows,"Submit print job")
        if rows and rows[0].startswith("OK|"):self.name_var.set("");self.refresh_all()
    def selected_pid(self, tree):
        selected=tree.selection()
        if not selected:messagebox.showinfo("Select a row","Select a job row first.");return None
        vals=tree.item(selected[0],"values")
        try:return int(vals[0] if tree==self.jobs_tree or tree==self.spool_tree else vals[1])
        except (ValueError,IndexError):return None
    def cancel_selected(self):
        pid=self.selected_pid(self.jobs_tree)
        if pid is None:return
        rows=self._call(f"CANCEL|{pid}");self.show_response(rows,"Cancel job");self.refresh_all()
    def refresh_memory(self):
        rows=self._call("SPOOLMAP");self.spool_tree.delete(*self.spool_tree.get_children())
        for row in rows:
            p=row.split("|")
            if p[0]=="SPOOLMAP" and len(p)>=3:self.spool_map.configure(text=p[2]);self.spool_map_info.configure(text=f"{p[1]} / 100 KB used  •  # allocated  •  . free")
            elif p[0]=="SPOOLJOB" and len(p)>=7:self.spool_tree.insert("","end",values=(p[1],p[2],p[3],p[4],p[5],p[6]))
        rows=self._call("DISKMAP")
        for row in rows:
            p=row.split("|")
            if p[0]=="DISKMAP" and len(p)>=3:self.disk_map.configure(text=p[2]);self.disk_map_info.configure(text=f"{p[1]} / 100 blocks used  •  # allocated  •  . free")
    def access_job(self):
        pid=simpledialog.askinteger("Access spooled job","Enter the job PID:",parent=self,minvalue=2001)
        if pid is None:return
        self.show_response(self._call(f"ACCESS|{pid}"),"Update LRU timestamp");self.refresh_memory()
    def evict_job(self):
        if not messagebox.askyesno("Evict completed job","Evict the least recently used completed job from spool memory?"):return
        self.show_response(self._call("EVICT"),"LRU eviction");self.refresh_all()
    def run_schedule(self, mode):
        rows=self._call(f"SCHEDULE|{mode}");self.write_log(rows);self.refresh_all()
    def run_deadlock(self):
        rows=self._call("DEADLOCK");self.write_log(rows)
    def write_log(self, rows):
        self.log.configure(state="normal");self.log.delete("1.0","end")
        for row in rows:
            p=row.split("|")
            if p[0]=="SCHEDULE":self.log.insert("end",f"{p[1]}\n"+"-"*60+"\n")
            elif p[0]=="STEP":self.log.insert("end",f"PID {p[1]} ({p[2]}): QUEUED → PRINTING at t={p[3]}\n")
            elif p[0]=="FINISH":self.log.insert("end",f"PID {p[1]} ({p[2]}): DONE at t={p[3]}  |  Wait={p[4]}  |  Turnaround={p[5]}\n")
            elif p[0]=="AVERAGE":self.log.insert("end",f"\nAverage waiting time: {p[1]}\nAverage turnaround time: {p[2]}\n")
            elif p[0] in ("INFO","RESULT","DEAD","OK","ERR"):self.log.insert("end"," • "+ " | ".join(p[1:])+"\n")
        self.log.configure(state="disabled");self.notebook.select(self.scheduling_tab)
    def refresh_files(self):
        rows=self._call("FILES");self.files_tree.delete(*self.files_tree.get_children())
        for row in rows:
            p=row.split("|")
            if p[0]=="FILE" and len(p)>=7:self.files_tree.insert("","end",values=(p[1],p[2],p[3],p[4],p[5],p[6]))
    def search_file(self):
        pid=simpledialog.askinteger("Search file","Enter the job PID:",parent=self,minvalue=2001)
        if pid is None:return
        self.show_response(self._call(f"FILESEARCH|{pid}"),"File search")
    def delete_file(self):
        pid=self.selected_pid(self.files_tree)
        if pid is None:return
        if not messagebox.askyesno("Delete spooled file",f"Delete the file associated with PID {pid}? This cannot be undone."):return
        self.show_response(self._call(f"FILEDELETE|{pid}"),"Delete file");self.refresh_all()
    def show_response(self, rows, title):
        if not rows:return
        messages=[]
        for row in rows:
            p=row.split("|")
            if p[0] in ("OK","ERR"):messages.append(" | ".join(p[1:]))
        if messages:
            is_error=any(r.startswith("ERR|") for r in rows)
            (messagebox.showerror if is_error else messagebox.showinfo)(title,"\n".join(messages))
    def on_close(self):
        self.backend.close();self.destroy()

if __name__ == "__main__":
    try: App().mainloop()
    except FileNotFoundError as exc:
        root=tk.Tk();root.withdraw();messagebox.showerror("Build required",str(exc));root.destroy();sys.exit(1)
