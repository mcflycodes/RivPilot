#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_1843121198482305422);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_8157243703093098602);
void car_H_mod_fun(double *state, double *out_1197645841144663685);
void car_f_fun(double *state, double dt, double *out_6313879469005182355);
void car_F_fun(double *state, double dt, double *out_5334549124849078723);
void car_h_25(double *state, double *unused, double *out_2260732833747612706);
void car_H_25(double *state, double *unused, double *out_248524919116181476);
void car_h_24(double *state, double *unused, double *out_2817538611944262184);
void car_H_24(double *state, double *unused, double *out_3309400679686141660);
void car_h_30(double *state, double *unused, double *out_6379144642970929178);
void car_H_30(double *state, double *unused, double *out_6668165422375435279);
void car_h_26(double *state, double *unused, double *out_2962871353321859162);
void car_H_26(double *state, double *unused, double *out_408329144994130428);
void car_h_27(double *state, double *unused, double *out_7262406101408458351);
void car_H_27(double *state, double *unused, double *out_2552627178059846457);
void car_h_29(double *state, double *unused, double *out_7546888444047070915);
void car_H_29(double *state, double *unused, double *out_132367478054970638);
void car_h_28(double *state, double *unused, double *out_4225620049964125666);
void car_H_28(double *state, double *unused, double *out_2095997749620296889);
void car_h_31(double *state, double *unused, double *out_1985538771463106817);
void car_H_31(double *state, double *unused, double *out_217878957239221048);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}