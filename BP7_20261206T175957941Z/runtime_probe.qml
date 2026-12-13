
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
