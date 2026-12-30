/* Print Spooler and Document Queue Manager - C backend
   Line protocol: one command per line, one response record per line, terminated by END.
   Build: gcc -std=c11 -O2 -Wall -Wextra spooler_backend.c -o spooler_backend.exe
*/
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>

#define MAX_JOBS 30
#define SPOOL_SIZE 100
#define DISK_BLOCKS 100
#define BLOCK_KB 4
#define NP 3
#define NR 2

enum { QUEUED, PRINTING, DONE, CANCELLED };
typedef struct {
    int pid; char name[64]; char sender[64]; int size; int priority; int state;
    int inSpool; int spoolStart; int lastUsed; int hasFile; int fileStart; int fileLen;
} Job;
static Job jobs[MAX_JOBS];
static int jobCount = 0, nextPID = 2001, clockTick = 0;
static int spool[SPOOL_SIZE] = {0}, disk[DISK_BLOCKS] = {0};

static const char *stateName(int s) {
    switch (s) { case QUEUED: return "QUEUED"; case PRINTING: return "PRINTING"; case DONE: return "DONE"; default: return "CANCELLED"; }
}
static int findJob(int pid) { for (int i=0;i<jobCount;i++) if (jobs[i].pid==pid) return i; return -1; }
static int allocSpool(int size) { int run=0; for(int i=0;i<SPOOL_SIZE;i++){run=spool[i]?0:run+1;if(run==size)return i-size+1;}return -1; }
static void freeSpool(int j) { if(!jobs[j].inSpool)return; for(int k=0;k<jobs[j].size;k++)spool[jobs[j].spoolStart+k]=0; jobs[j].inSpool=0; }
static int evictLRU(void) { int v=-1; for(int i=0;i<jobCount;i++) if(jobs[i].inSpool&&jobs[i].state==DONE&&(v<0||jobs[i].lastUsed<jobs[v].lastUsed))v=i; if(v<0)return 0; freeSpool(v); return 1; }
static int allocDisk(int blocks) { int run=0; for(int i=0;i<DISK_BLOCKS;i++){run=disk[i]?0:run+1;if(run==blocks)return i-blocks+1;}return -1; }
static void freeFile(int j) { if(!jobs[j].hasFile)return; for(int k=0;k<jobs[j].fileLen;k++)disk[jobs[j].fileStart+k]=0; jobs[j].hasFile=0; }
static int countState(int s){int n=0;for(int i=0;i<jobCount;i++)if(jobs[i].state==s)n++;return n;}
static int countSpool(void){int n=0;for(int i=0;i<SPOOL_SIZE;i++)if(spool[i])n++;return n;}
static int countDisk(void){int n=0;for(int i=0;i<DISK_BLOCKS;i++)if(disk[i])n++;return n;}
static void endResponse(void){putchar('\n');puts("END");fflush(stdout);}
static void printJob(const Job *j){printf("JOB|%d|%s|%s|%d|%d|%s|%d|%d|%d|%d|%d|%d\n",j->pid,j->name,j->sender,j->size,j->priority,stateName(j->state),j->inSpool,j->spoolStart,j->lastUsed,j->hasFile,j->fileStart,j->fileLen);}
static int detectDeadlock(int alloc[NP][NR], int req[NP][NR], int avail[NR], int emit){
    int work[NR],finish[NP],progress=1,dead=0; for(int r=0;r<NR;r++)work[r]=avail[r];
    for(int i=0;i<NP;i++){finish[i]=1;for(int r=0;r<NR;r++)if(alloc[i][r])finish[i]=0;}
    while(progress){progress=0;for(int i=0;i<NP;i++){if(finish[i])continue;int ok=1;for(int r=0;r<NR;r++)if(req[i][r]>work[r])ok=0;if(ok){for(int r=0;r<NR;r++)work[r]+=alloc[i][r];finish[i]=1;progress=1;}}}
    for(int i=0;i<NP;i++) { if(!finish[i]) { if(emit) printf("DEAD|P%d\n",i+1); dead++; } }
    return dead;
}
static void command(char *line){
    char *cmd=strtok(line,"|\r\n"); if(!cmd){puts("ERR|Empty command");endResponse();return;}
    if(!strcmp(cmd,"DASH")){
#ifdef _WIN32
        const char *os="Windows (spoolsv.exe)";
#elif defined(__linux__)
        const char *os="Linux (CUPS/cupsd)";
#else
        const char *os="Unix-like";
#endif
        printf("DASH|%s|%s|%d|%d|%d|%d|%d\n",os,countState(PRINTING)?"BUSY":"READY",countState(QUEUED),countState(PRINTING),countState(DONE),countSpool(),countDisk());
    } else if(!strcmp(cmd,"LIST")) { for(int i=0;i<jobCount;i++)printJob(&jobs[i]);
    } else if(!strcmp(cmd,"SUBMIT")){
        char *name=strtok(NULL,"|\r\n"),*sender=strtok(NULL,"|\r\n"),*ss=strtok(NULL,"|\r\n"),*ps=strtok(NULL,"|\r\n");
        if(!name||!sender||!ss||!ps){puts("ERR|Provide document name, sender, size and priority");}
        else if(jobCount>=MAX_JOBS){puts("ERR|Job table is full");}
        else {char *e1,*e2;long size=strtol(ss,&e1,10),pri=strtol(ps,&e2,10);if(*e1||*e2||size<1||size>SPOOL_SIZE||pri<1||pri>5){puts("ERR|Size must be 1-100 KB and priority must be 1-5");}
            else {int blocks=((int)size+BLOCK_KB-1)/BLOCK_KB;int fs=allocDisk(blocks);if(fs<0)puts("ERR|No contiguous disk space; job rejected");else {int start;while((start=allocSpool((int)size))<0){if(!evictLRU())break;}if(start<0)puts("ERR|Spool buffer full; job rejected");else {Job j={0};j.pid=nextPID++;snprintf(j.name,sizeof j.name,"%s",name);snprintf(j.sender,sizeof j.sender,"%s",sender);j.size=(int)size;j.priority=(int)pri;j.state=QUEUED;j.inSpool=1;j.spoolStart=start;j.lastUsed=++clockTick;j.hasFile=1;j.fileStart=fs;j.fileLen=blocks;for(int k=0;k<j.size;k++)spool[start+k]=j.pid;for(int k=0;k<blocks;k++)disk[fs+k]=j.pid;jobs[jobCount++]=j;printf("OK|Job %d submitted; memory KB %d-%d; disk blocks %d-%d",j.pid,start,start+j.size-1,fs,fs+blocks-1);}}}}
    } else if(!strcmp(cmd,"CANCEL")){
        char *v=strtok(NULL,"|\r\n");int pid=v?atoi(v):0;int i=findJob(pid);if(i<0||jobs[i].state!=QUEUED)puts("ERR|Queued job not found");else{jobs[i].state=CANCELLED;freeSpool(i);freeFile(i);printf("OK|Job %d cancelled; spool memory and disk file released",pid);}
    } else if(!strcmp(cmd,"SCHEDULE")){
        char *mode=strtok(NULL,"|\r\n");int order[MAX_JOBS],n=0,time=0;double avgWT=0,avgTAT=0;int byPriority=mode&&!strcmp(mode,"PRIORITY");
        for(int i=0;i<jobCount;i++)if(jobs[i].state==QUEUED)order[n++]=i;
        if(!mode||(!byPriority&&strcmp(mode,"SJF")))puts("ERR|Use SJF or PRIORITY");else if(!n)puts("ERR|No queued print jobs");else{
            for(int i=0;i<n-1;i++)for(int j=i+1;j<n;j++){Job *a=&jobs[order[i]],*b=&jobs[order[j]];int swap=byPriority?(b->priority<a->priority):(b->size<a->size);if(!swap&&((byPriority?b->priority==a->priority:b->size==a->size)&&b->pid<a->pid))swap=1;if(swap){int t=order[i];order[i]=order[j];order[j]=t;}}
            printf("SCHEDULE|%s",byPriority?"Priority scheduling":"Shortest Job First");for(int k=0;k<n;k++){Job *j=&jobs[order[k]];int wait=time;j->state=PRINTING;printf("\nSTEP|%d|%s|%d|%d",j->pid,j->name,time,wait);time+=j->size;j->state=DONE;j->lastUsed=++clockTick;printf("\nFINISH|%d|%s|%d|%d|%d",j->pid,j->name,time,wait,time);avgWT+=wait;avgTAT+=time;}printf("\nAVERAGE|%.2f|%.2f",avgWT/n,avgTAT/n);
        }
    } else if(!strcmp(cmd,"DEADLOCK")){
        int a[NP][NR]={{1,0},{0,1},{0,0}},r[NP][NR]={{0,1},{1,0},{0,0}},v[NR]={0,0};puts("INFO|R1=Printer; R2=Paper Tray");puts("INFO|P1 holds Printer and requests Paper Tray");puts("INFO|P2 holds Paper Tray and requests Printer");int d=detectDeadlock(a,r,v,1);if(d){puts("RESULT|Deadlock detected; simulating recovery by aborting P2");a[1][0]=a[1][1]=0;r[1][0]=r[1][1]=0;v[1]=1;if(!detectDeadlock(a,r,v,1))puts("RESULT|System is deadlock-free after recovery");}else puts("RESULT|No deadlock detected");
    } else if(!strcmp(cmd,"SPOOLMAP")){
        char map[101];for(int i=0;i<SPOOL_SIZE;i++)map[i]=spool[i]?'#':'.';map[100]='\0';printf("SPOOLMAP|%d|%s\n",countSpool(),map);for(int i=0;i<jobCount;i++)if(jobs[i].inSpool)printf("SPOOLJOB|%d|%s|%d|%d|%s|%d\n",jobs[i].pid,jobs[i].name,jobs[i].spoolStart,jobs[i].size,stateName(jobs[i].state),jobs[i].lastUsed);
    } else if(!strcmp(cmd,"ACCESS")){
        char *v=strtok(NULL,"|\r\n");int pid=v?atoi(v):0,i=findJob(pid);if(i<0||!jobs[i].inSpool)puts("ERR|Job is not in spool buffer");else{jobs[i].lastUsed=++clockTick;printf("OK|Job %d accessed; LRU timestamp %d",pid,jobs[i].lastUsed);}
    } else if(!strcmp(cmd,"EVICT")){if(!evictLRU())puts("ERR|No completed job in spool buffer");else puts("OK|Least recently used completed job evicted");
    } else if(!strcmp(cmd,"FILES")){for(int i=0;i<jobCount;i++)if(jobs[i].hasFile)printf("FILE|%s.spl|%d|%d|%d|%s|%d\n",jobs[i].name,jobs[i].pid,jobs[i].fileStart,jobs[i].fileLen,jobs[i].sender,jobs[i].size);
    } else if(!strcmp(cmd,"FILESEARCH")){
        char *v=strtok(NULL,"|\r\n");int pid=v?atoi(v):0,i=findJob(pid);if(i<0||!jobs[i].hasFile)puts("ERR|File not found");else printf("OK|%s.spl; blocks %d-%d; size %d KB; owner %s",jobs[i].name,jobs[i].fileStart,jobs[i].fileStart+jobs[i].fileLen-1,jobs[i].size,jobs[i].sender);
    } else if(!strcmp(cmd,"FILEDELETE")){
        char *v=strtok(NULL,"|\r\n");int pid=v?atoi(v):0,i=findJob(pid);if(i<0||!jobs[i].hasFile||jobs[i].state==QUEUED||jobs[i].state==PRINTING)puts("ERR|File cannot be deleted: not found or still in use");else{freeFile(i);printf("OK|File of job %d deleted; blocks released",pid);}
    } else if(!strcmp(cmd,"DISKMAP")){char map[101];for(int i=0;i<DISK_BLOCKS;i++)map[i]=disk[i]?'#':'.';map[100]='\0';printf("DISKMAP|%d|%s",countDisk(),map);
    } else if(!strcmp(cmd,"QUIT")){puts("BYE");endResponse();exit(0);
    } else puts("ERR|Unknown command");
    endResponse();
}
int main(void){char line[512];setvbuf(stdout,NULL,_IOLBF,0);while(fgets(line,sizeof line,stdin))command(line);return 0;}
