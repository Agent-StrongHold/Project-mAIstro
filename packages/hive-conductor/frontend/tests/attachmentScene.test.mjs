import test from 'node:test';
import assert from 'node:assert/strict';
import {attach, detach, openScene, position} from '../src/packages/canvas/lib/attachmentScene.ts';

const obj = (id, sockets = []) => ({id, name:id, sockets, x:10, y:20, width:100, height:100, color:'#000000', background:'#ffffff', text:''});
const car = obj('car', [{name:'seat',x:80,y:60}]);
const person = obj('person', [{name:'hand',x:30,y:20}]);
const ball = obj('ball', [{name:'center',x:5,y:5}]);
function seated() {
  return attach(attach([car,person,ball], person, 'car','seat'), ball,'person','hand');
}
test('nested attachment follows motion, persists, and detaches in place', () => {
  const layers = seated();
  layers[0] = {...layers[0],x:70};
  layers[2] = {...layers[2],x:3};
  const loaded = openScene(JSON.stringify({version:1,layers}));
  assert.deepEqual(position(loaded,loaded[2]),{x:183,y:100});
  const released = detach(loaded,loaded[2]);
  loaded[0].x += 100;
  assert.deepEqual(position(loaded,released),{x:183,y:100});
});
test('invalid parent, socket, or cycle is refused', () => {
  const layers = seated();
  assert.throws(() => attach(layers,car,'ball','center'));
  assert.throws(() => attach(layers,ball,'person','missing'));
  assert.throws(() => openScene(JSON.stringify({version:1,layers: layers.slice(1)})));
});
