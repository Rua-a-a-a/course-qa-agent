"""Offline maintenance CLI. No live API calls or automatic knowledge-base writes."""
import argparse
import json
import sys

from app.index_rebuild import plan,rebuild,restore,_worker,_verify_worker


def main():
    parser=argparse.ArgumentParser(description="安全重建教材及管理员发布的 Chroma 索引")
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--apply",action="store_true",help="真正重建并切换")
    group.add_argument("--restore",metavar="BACKUP_DIR_NAME",help="恢复指定备份")
    group.add_argument("--worker",nargs=2,help=argparse.SUPPRESS)
    group.add_argument("--verify-worker",nargs=2,help=argparse.SUPPRESS)
    parser.add_argument("--confirm-stopped",action="store_true",help="确认所有服务和索引相关进程已停止")
    args=parser.parse_args()
    if args.worker:
        _worker(*args.worker)
        return
    if args.verify_worker:
        _verify_worker(*args.verify_worker)
        return
    if (args.apply or args.restore) and not args.confirm_stopped:
        parser.error("请先停止所有前后端、CLI 和评测任务，再添加 --confirm-stopped。")
    if args.apply:
        result=rebuild()
    elif args.restore:
        result=restore(args.restore)
    else:
        result={"status":"plan_only",**plan()}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    print("INDEX REBUILD OK" if args.apply else "INDEX RESTORE OK" if args.restore else "INDEX PLAN OK")


if __name__=="__main__":
    main()
