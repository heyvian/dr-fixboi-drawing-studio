const ifc = Buffer.from(`ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [ReferenceView]'),'2;1');
FILE_NAME('fixture.ifc','2026-01-01T00:00:00',('Drawing Studio'),('Drawing Studio'),'Test','Test','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCAXIS2PLACEMENT3D(#1,$,$);
#3=IFCDIRECTION((0.,0.,1.));
#4=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#2,$);
#5=IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.);
#6=IFCUNITASSIGNMENT((#5));
#7=IFCPROJECT('0AAAAABBBBBCCCCCDDDDDD',$,'Project',$,$,$,$,(#4),#6);
#8=IFCCARTESIANPOINT((0.,0.));
#9=IFCAXIS2PLACEMENT2D(#8,$);
#10=IFCRECTANGLEPROFILEDEF(.AREA.,$,#9,4000.,200.);
#11=IFCEXTRUDEDAREASOLID(#10,#2,#3,3000.);
#12=IFCSHAPEREPRESENTATION(#4,'Body','SweptSolid',(#11));
#13=IFCPRODUCTDEFINITIONSHAPE($,$,(#12));
#14=IFCLOCALPLACEMENT($,#2);
#15=IFCWALL('0BBBBBAAAAACCCCCDDDDDD',$,'Wall',$,$,#14,#13,$,.NOTDEFINED.);
ENDSEC;
END-ISO-10303-21;
`);

const geometry = Buffer.alloc(36);
[0, 0, 0, 3, 0, 0, 0, 2, 0].forEach((coordinate, index) => geometry.writeFloatLE(coordinate, index * 4));
const gltf = {
  asset: { version: '2.0' },
  scene: 0,
  scenes: [{ nodes: [0] }],
  nodes: [{ mesh: 0, name: 'Wall', translation: [1, 2, 3] }],
  meshes: [{ primitives: [{ attributes: { POSITION: 0 } }] }],
  accessors: [{ bufferView: 0, componentType: 5126, count: 3, type: 'VEC3', min: [0, 0, 0], max: [3, 2, 0] }],
  bufferViews: [{ buffer: 0, byteOffset: 0, byteLength: geometry.length }],
  buffers: [{ uri: 'wall.bin', byteLength: geometry.length }]
};

function glbFixture() {
  const json = Buffer.from(JSON.stringify({ ...gltf, buffers: [{ byteLength: geometry.length }] }));
  const padded = Math.ceil(json.length / 4) * 4;
  const output = Buffer.alloc(28 + padded + geometry.length);
  output.write('glTF');
  output.writeUInt32LE(2, 4);
  output.writeUInt32LE(output.length, 8);
  output.writeUInt32LE(padded, 12);
  output.write('JSON', 16);
  output.fill(32, 20, 20 + padded);
  json.copy(output, 20);
  output.writeUInt32LE(geometry.length, 20 + padded);
  output.write('BIN\0', 24 + padded);
  geometry.copy(output, 28 + padded);
  return output;
}

module.exports = { ifc, gltf: Buffer.from(JSON.stringify(gltf)), geometry, glb: glbFixture() };
