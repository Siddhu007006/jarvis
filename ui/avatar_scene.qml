import QtQuick
import QtQuick.Window
import QtQuick3D
import QtQuick3D.AssetUtils

Item {
    id: scene
    width: 280
    height: 410

    property url assetUrl
    property real renderScale: 1
    property bool constrainPixels: false
    property bool colorManaged: true
    property bool multisample: false
    readonly property bool supersample: multisample && width <= 214
    readonly property real effectiveRenderScale: constrainPixels ? Math.min(renderScale,
        Math.sqrt(223440 / Math.max(1, width * height * Screen.devicePixelRatio * Screen.devicePixelRatio))) : renderScale
    property real cameraYaw: 0
    property string statusText: ""
    readonly property int loadStatus: asset.status
    readonly property string loadError: asset.errorString
    property vector3d actorOffset: Qt.vector3d(0, -85, 0)
    property real actorScale: 100

    property int litMaterialCount: 0

    function lightSurface(source) {
        if (!source.baseColorMap)
            return false
        source.lighting = PrincipledMaterial.FragmentLighting
        source.metalness = 0.0
        source.roughness = source.objectName === "cloth1" ? 0.48 : 0.72
        source.specularAmount = source.objectName === "cloth1" ? 0.34 : 0.12
        source.baseColorMap.generateMipmaps = true
        source.baseColorMap.minFilter = Texture.Linear
        source.baseColorMap.magFilter = Texture.Linear
        source.baseColorMap.mipFilter = Texture.Linear
        return true
    }

    View3D {
        objectName: "avatarViewport"
        anchors.fill: parent
        smooth: true
        explicitTextureWidth: scene.effectiveRenderScale < 1 ? Math.max(1, Math.round(width * Screen.devicePixelRatio * scene.effectiveRenderScale)) : 0
        explicitTextureHeight: scene.effectiveRenderScale < 1 ? Math.max(1, Math.round(height * Screen.devicePixelRatio * scene.effectiveRenderScale)) : 0
        camera: camera
        environment: SceneEnvironment {
            backgroundMode: SceneEnvironment.Transparent
            antialiasingMode: scene.supersample ? SceneEnvironment.SSAA
                                               : scene.multisample ? SceneEnvironment.MSAA : SceneEnvironment.NoAA
            antialiasingQuality: SceneEnvironment.Medium
            tonemapMode: scene.colorManaged ? SceneEnvironment.TonemapModeLinear : SceneEnvironment.TonemapModeNone
        }

        Node {
            eulerRotation.y: scene.cameraYaw
            PerspectiveCamera {
                id: camera
                z: 292
                clipNear: 1
                clipFar: 1000
                fieldOfView: 42
            }
        }
        DirectionalLight {
            brightness: 0.54
            color: "#fffbf6"
            ambientColor: "#aab0bf"
            eulerRotation: Qt.vector3d(-23, -27, 0)
        }
        DirectionalLight {
            brightness: 0.38
            color: "#edf0ff"
            eulerRotation: Qt.vector3d(-3, 58, 0)
        }
        RuntimeLoader {
            objectName: "avatarRigLoader"
            id: asset
            source: scene.assetUrl
            position: scene.actorOffset
            scale: Qt.vector3d(scene.actorScale, scene.actorScale, scene.actorScale)
        }
    }

    Text {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 5
        width: parent.width - 20
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        visible: text.length > 0
        text: scene.statusText
        textFormat: Text.PlainText
        color: "#f4f0ff"
        style: Text.Outline
        styleColor: "#352640"
        font.pixelSize: 13
        font.weight: Font.DemiBold
    }
}
