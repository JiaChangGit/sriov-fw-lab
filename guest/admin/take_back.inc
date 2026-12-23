/*
 * 裝置還有人在用，管理的人就要把它收回來。
 * A（VF0）登記了核心的歸還通知，收到就停手；C（VF2）沒有登記，一直做；B（VF1）全程照常工作。
 * 收回用的是一般的 vfio-pci 解除綁定，由另一個程序去等，才看得到「等的人」當下的樣子。
 */
#define TAKE_BACK_BUSY_MS 3000
#define TAKE_BACK_SIGNAL_MS 2000

/* 還登記在 VFIO 底下時，裝置目錄裡有一個 vfio-dev/vfioN。 */
static int vfio_registered(const struct admin *a)
{
    char path[PATH_MAX];
    int count;
    snprintf(path,sizeof(path),"/sys/bus/pci/devices/%s/vfio-dev",a->bdf);
    count=directory_entries(path);
    if (count<0) return errno==ENOENT?0:-1;
    return count;
}
/* S 是還會被訊號叫醒的等待，D 是連 SIGKILL 都要等的等待。 */
static int process_state(pid_t pid,char *state)
{
    char path[64],text[512],*end;
    snprintf(path,sizeof(path),"/proc/%d/stat",pid);
    if (lab_read_text(path,text,sizeof(text))) return -1;
    end=strrchr(text,')');
    if (!end||end[1]!=' '||!end[2]) { errno=EPROTO; return -1; }
    *state=end[2]; return 0;
}
static pid_t start_taker(const struct admin *a)
{
    printf("{\"event\":\"TAKE_BACK_START\",\"vf\":%u,\"registered\":%d,\"at_ms\":%" PRId64 "}\n",a->vf,vfio_registered(a),lab_now_ms());
    fflush(stdout);
    pid_t child=fork();
    if (child) return child;
    if (syscall(SYS_close_range,3u,UINT_MAX,0u)) _exit(125);
    _exit(lab_write_text("/sys/bus/pci/drivers/vfio-pci/unbind",a->bdf)?1:0);
}
static int taker_waiting(const struct admin *a,pid_t taker,const char *phase)
{
    char state;
    int status,registered=vfio_registered(a);
    pid_t got=waitpid(taker,&status,WNOHANG);
    if (got||registered<0||process_state(taker,&state)) { if (got>=0) errno=EPROTO; return -1; }
    printf("{\"event\":\"TAKE_BACK_WAITING\",\"vf\":%u,\"pid\":%d,\"phase\":\"%s\",\"process_state\":\"%c\",\"registered\":%d,\"at_ms\":%" PRId64 "}\n",a->vf,taker,phase,state,registered,lab_now_ms());
    return 0;
}
/* 等收回的程序結束；signal 是預期結束它的訊號，0 表示它應該自己正常結束。 */
static int taker_finish(struct admin *a,pid_t *taker,int signal_number)
{
    int status=0;
    pid_t got=0;
    int64_t deadline=lab_now_ms()+LAB_TIMEOUT_MS;
    char path[PATH_MAX]; struct stat st;
    while (!(got=waitpid(*taker,&status,WNOHANG))||(got<0&&errno==EINTR)) {
        if (lab_now_ms()>=deadline) { errno=ETIMEDOUT; return -1; }
        usleep(1000);
    }
    if (got!=*taker) return -1;
    *taker=0;
    int64_t now=lab_now_ms();
    if (signal_number?(!WIFSIGNALED(status)||WTERMSIG(status)!=signal_number):(!WIFEXITED(status)||WEXITSTATUS(status))) { errno=ECHILD; return -1; }
    snprintf(path,sizeof(path),"/sys/bus/pci/devices/%s/driver",a->bdf);
    if (!lstat(path,&st)||errno!=ENOENT) { errno=EBUSY; return -1; }
    a->bound=false;
    snprintf(path,sizeof(path),"/sys/bus/pci/devices/%s/driver_override",a->bdf);
    if (lab_write_text(path,"\n")||snapshot(a)) return -1;
    printf("{\"event\":\"TAKE_BACK_DONE\",\"vf\":%u,\"signal\":%d,\"registered\":%d,\"state\":%u,\"epoch\":%" PRIu64 ",\"flags\":%u,\"outstanding\":%u,\"at_ms\":%" PRId64 "}\n",a->vf,signal_number,vfio_registered(a),a->info.state,(uint64_t)a->info.epoch,a->info.hw_flags,a->info.outstanding,now);
    return 0;
}
static int close_gate(struct admin *a)
{
    struct toy_vf_ctl ctl;
    if (snapshot(a)||control(a,TOY_FENCE_VF,0,&ctl)) return -1;
    if (ctl.outstanding||!(ctl.hw_flags&TOY_HW_FLAGS_FENCED)) { errno=EBUSY; return -1; }
    return 0;
}
static int run_healthy(struct admin *a)
{
    struct lab_message m=a->current;
    m.type=LAB_RUN;
    return lab_send(a->connection,&m,lab_now_ms()+LAB_TIMEOUT_MS);
}
/* 收回後交給下一個人：他打開裝置時，舊的佇列設定必須已經清掉。 */
static int next_owner(struct admin *a,const char *pf,const char *device,const char *tenant)
{
    unsigned vf=a->vf;
    const char *count_path=a->count_path;
    if (release_owner(a)) return -1;
    isolated_owner_cleanup(a);
    *a=(struct admin){.pf=-1,.listen=-1,.connection=-1,.pidfd=-1,.management=-1,
        .vf=vf,.failpoint="",.fail_hit=1,.scenario="TAKE_BACK",.count_path=count_path,.take_back=2};
    if (isolated_owner_start(a,pf,device,tenant,16,4096)||owner_run(a)) return -1;
    return 0;
}
static int take_back_case(const char *pf,const char *device,const char *tenant)
{
    struct admin owners[3],*a=&owners[0],*b=&owners[1],*c=&owners[2];
    struct lab_message m;
    char count_path[PATH_MAX];
    bool enabled=false;
    pid_t taker=0;
    int ret=1,saved,status;
    snprintf(count_path,sizeof(count_path),"/sys/bus/pci/devices/%s/sriov_numvfs",pf);
    for (unsigned i=0;i<3;i++) owners[i]=(struct admin){.pf=-1,.listen=-1,.connection=-1,.pidfd=-1,.management=-1,
        .vf=i,.failpoint="",.fail_hit=1,.scenario="TAKE_BACK",.count_path=count_path,.healthy=true,.take_back=i?2:1};
    if (lab_write_text(count_path,"4\n")) goto out;
    enabled=true;
    for (unsigned i=0;i<3;i++) if (isolated_owner_start(&owners[i],pf,device,tenant,16,4096)||run_healthy(&owners[i])) goto out;
    for (unsigned i=0;i<3;i++) if (healthy_checkpoint(&owners[i],"started")) goto out;

    /* 一、好好商量：A 收到通知，停手、等管理者關門、歸還。 */
    if ((taker=start_taker(a))<0||tenant_message(a,&m,LAB_STOPPED,a->current.request_id+1)) goto out;
    if (lab_tuple(&m,a->original.vf,a->original.session,a->original.epoch,a->original.lease_token,a->original.operation)||
        m.ready_gen!=a->original.ready_gen) { errno=ESTALE; goto out; }
    a->current=m;
    if (owner_stop(a)||taker_finish(a,&taker,0)||healthy_checkpoint(b,"after_polite")) goto out;

    /* 二、對方不理：等三秒、送訊號給等的人都沒有用，C 還在正常讀寫。 */
    if ((taker=start_taker(c))<0) goto out;
    usleep(TAKE_BACK_BUSY_MS*1000);
    if (taker_waiting(c,taker,"ignored")||healthy_checkpoint(c,"ignored")||kill(taker,SIGTERM)) goto out;
    usleep(TAKE_BACK_SIGNAL_MS*1000);
    if (taker_waiting(c,taker,"signalled")||healthy_checkpoint(c,"signalled")||healthy_checkpoint(b,"while_waiting")) goto out;
    /* 先關門再結束程式：關門之後，舊程式送出的工作不會再碰到記憶體。 */
    if (close_gate(c)) goto out;
    if (snapshot(c)) goto out;
    printf("{\"event\":\"TAKE_BACK_KILL\",\"vf\":%u,\"pid\":%d,\"epoch\":%" PRIu64 ",\"at_ms\":%" PRId64 "}\n",c->vf,c->child,(uint64_t)c->info.epoch,lab_now_ms());
    if (syscall(SYS_pidfd_send_signal,c->pidfd,SIGKILL,NULL,0)||lab_wait(c->pidfd,POLLIN,lab_now_ms()+LAB_TIMEOUT_MS)) goto out;
    if (waitpid(c->child,&status,0)!=c->child) goto out;
    c->child_reaped=true;
    if (!WIFSIGNALED(status)||WTERMSIG(status)!=SIGKILL) { errno=ECHILD; goto out; }
    if (taker_finish(c,&taker,SIGTERM)||healthy_checkpoint(b,"after_forced")) goto out;

    /* 三、收回來的兩份都交給新的人用。 */
    if (next_owner(a,pf,device,tenant)||next_owner(c,pf,device,tenant)||healthy_checkpoint(b,"after_next_owners")) goto out;
    m=b->current; m.type=LAB_STOP_REQUEST; m.payload_len=16; memset(m.payload,0,16);
    if (lab_send(b->connection,&m,lab_now_ms()+LAB_TIMEOUT_MS)||tenant_message(b,&m,LAB_STOPPED,b->current.request_id+1)||
        lab_tuple(&m,b->original.vf,b->original.session,b->original.epoch,b->original.lease_token,b->original.operation)||
        m.ready_gen!=b->original.ready_gen) goto out;
    b->current=m;
    /* 重置過的 VF 要在期限內重新設定或撤掉；先通知三個人，再逐一收尾，不讓第一個等太久。 */
    for (unsigned i=0;i<3;i++) if (owner_stop_begin(&owners[i])) goto out;
    for (unsigned i=0;i<3;i++) if (owner_stop_finish(&owners[i])||release_owner(&owners[i])) goto out;
    if (lab_write_text(count_path,"0\n")) goto out;
    enabled=false;
    for (unsigned i=0;i<8;i++) {
        struct toy_vf_info info={.hdr=header(sizeof(info)),.vf=i};
        if (ioctl(b->pf,TOY_GET_VF,&info)||info.state||info.reserve||info.outstanding||info.lease_token||info.hw_flags!=1) { errno=EIO; goto out; }
        printf("{\"event\":\"TAKE_BACK_FINAL\",\"vf\":%u,\"state\":%u,\"reserve\":%u,\"outstanding\":%u,\"flags\":%u,\"lease\":%" PRIu64 "}\n",i,info.state,info.reserve,info.outstanding,info.hw_flags,(uint64_t)info.lease_token);
    }
    puts("{\"event\":\"M3_CASE\",\"id\":\"TAKE_BACK\",\"status\":\"PASS\",\"taken_back\":2,\"all_free\":true}");
    puts("LAB_RESULT=PASS"); ret=0;
out:
    saved=errno;
    /* 先結束使用者，等著收回的程序才走得掉。 */
    for (unsigned i=0;i<3;i++) if (owners[i].child>0&&!owners[i].child_reaped) (void)kill(owners[i].child,SIGKILL);
    if (taker>0) while (waitpid(taker,&status,0)<0&&errno==EINTR) {}
    for (unsigned i=0;i<3;i++) isolated_owner_cleanup(&owners[i]);
    if (enabled&&lab_write_text(count_path,"0\n")) fprintf(stderr,"LABD_DISABLE_FAILED errno=%d\n",errno);
    if (ret) {
        fprintf(stderr,"LABD_ERROR scenario=take-back errno=%d message=%s\n",saved,strerror(saved));
        printf("{\"event\":\"M3_CASE\",\"id\":\"TAKE_BACK\",\"status\":\"FAIL\",\"errno\":%d}\n",saved);
        puts("LAB_RESULT=FAIL");
    }
    return ret;
}
