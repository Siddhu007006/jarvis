"""Render exported VRM geometry in the installed Qt Quick 3D runtime."""
import json
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

os.environ["QSG_RENDER_LOOP"] = "basic"
from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QTimer, QUrl
from PyQt6.QtGui import QColor, QGuiApplication
from PyQt6.QtQuick import QQuickView

QML = """
import QtQuick
import QtQuick3D
import QtQuick3D.AssetUtils
Item {
    width: 700; height: 780
    property url modelUrl
    property alias loadStatus: subject.status
    property alias loadError: subject.errorString
    View3D {
        anchors.fill: parent
        OrthographicCamera {
            y: 140; z: 500
            horizontalMagnification: 3.5
            verticalMagnification: 3.5
        }
        DirectionalLight { eulerRotation.x: -23; brightness: 1.2 }
        DirectionalLight { eulerRotation.y: -50; brightness: 0.35 }
        environment: SceneEnvironment {
            backgroundMode: SceneEnvironment.Color
            clearColor: "#23252d"
        }
        Node {
            scale: Qt.vector3d(100,100,100)
            RuntimeLoader { id: subject; objectName: "asset"; source: modelUrl }
        }
    }
}
"""


def main():
    output, label = Path(sys.argv[1]), sys.argv[2]
    source = output / f"BlackPrince_BP7_{label}.vrm"
    scene = output / "runtime_probe.qml"
    glb = output / f"runtime_{label}_temp.glb"
    # RuntimeLoader selects the importer by suffix. The two files contain the
    # exact same GLB bytes. No source data or runtime code is patched.
    shutil.copyfile(source, glb)
    scene.write_text(QML, encoding="utf-8")
    app=QGuiApplication([])
    view=QQuickView()
    view.setColor(QColor("#23252d"))
    view.setSource(QUrl.fromLocalFile(str(scene.resolve())))
    root=view.rootObject()
    report={"source":source.name, "runtime":"Qt Quick 3D RuntimeLoader",
            "scope":"GLB geometry and Qt-supported materials. This test does not implement VRM-specific MToon, look-at, or spring behavior."}

    def fail():
        report["timeout"]=True
        app.exit(3)

    def snapshot():
        if root.property("loadStatus")==0:
            return
        try:
            loader=root.findChild(QObject,"asset")
            if root.property("loadStatus")!=1:
                report.update(status=root.property("loadStatus"),error=root.property("loadError"))
                app.exit(4)
                return
            frame=view.grabWindow()
            classes=Counter(o.metaObject().className() for o in loader.findChildren(QObject))
            nodes=[o for o in loader.findChildren(QObject) if o.objectName() in ("arm_Upper_L","hand_L")]
            clips=[o for o in loader.findChildren(QObject) if any(x in o.metaObject().className()
                                                                  for x in ("Timeline","Animation"))]
            image=output/f"qt_runtime_{label}.png"
            frame.save(str(image))
            report.update(status=1,width=frame.width(),height=frame.height(),
                          distinct_sampled_colors=len({frame.pixel(x,y) for y in range(0,frame.height(),8)
                                                                     for x in range(0,frame.width(),8)}),
                          renderer=str(view.rendererInterface().graphicsApi()), nodes=[o.objectName() for o in nodes],
                          animation_objects=[(o.objectName(),o.metaObject().className()) for o in clips], classes=dict(classes))
            app.exit(0 if not frame.isNull() and classes else 5)
        except Exception as exc:
            report["exception"]=repr(exc)
            app.exit(6)

    code=2
    try:
        if root is None:
            report["qml_errors"]=[e.toString() for e in view.errors()]
        else:
            root.setProperty("modelUrl",QUrl.fromLocalFile(str(glb.resolve())))
            view.show()
            timer=QTimer()
            timer.timeout.connect(snapshot)
            timer.start(500)
            QTimer.singleShot(12000,fail)
            code=app.exec()
            timer.stop()
    finally:
        view.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(view,QEvent.Type.DeferredDelete)
        glb.unlink()
        report["exit_code"]=code
        (output/f"qt_runtime_{label}.json").write_text(json.dumps(report,indent=2))
        print(json.dumps(report,ensure_ascii=True))
    return code


if __name__=="__main__":
    sys.exit(main())

