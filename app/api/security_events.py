"""Central security-event viewer for privileged administrators."""
from fastapi import APIRouter, Depends, Query
from app.database import managed_connection


def build_security_events_router(require_roles):
    router=APIRouter(tags=['Security events'])
    @router.get('/api/security/events')
    def events(limit:int=Query(100,ge=1,le=300),offset:int=Query(0,ge=0),severity:str|None=None,user=Depends(require_roles('ADMIN'))):
        sql='SELECT e.*,u.username FROM security_events e LEFT JOIN users u ON u.id=e.user_id WHERE 1=1'
        args=[]
        if severity:
            if severity not in ('INFO','WARNING','HIGH','CRITICAL'):
                from fastapi import HTTPException
                raise HTTPException(400,'Niveau de gravité invalide')
            sql+=' AND e.severity=?';args.append(severity)
        with managed_connection() as con:
            total=con.execute('SELECT COUNT(*) FROM security_events'+(' WHERE severity=?' if severity else ''),([severity] if severity else [])).fetchone()[0]
            rows=con.execute(sql+' ORDER BY e.id DESC LIMIT ? OFFSET ?',args+[limit,offset]).fetchall()
        return {'items':[dict(r) for r in rows],'total':total,'limit':limit,'offset':offset}
    return router
