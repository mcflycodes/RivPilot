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
void car_err_fun(double *nom_x, double *delta_x, double *out_7549413478229087964);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_6414467327120258748);
void car_H_mod_fun(double *state, double *out_8325074459795025472);
void car_f_fun(double *state, double dt, double *out_7025064177771911075);
void car_F_fun(double *state, double dt, double *out_6019106352964118434);
void car_h_25(double *state, double *unused, double *out_5509714556949694531);
void car_H_25(double *state, double *unused, double *out_3624646654024496193);
void car_h_24(double *state, double *unused, double *out_1721284269319214085);
void car_H_24(double *state, double *unused, double *out_3154189171981157469);
void car_h_30(double *state, double *unused, double *out_9147164085203716881);
void car_H_30(double *state, double *unused, double *out_3495307706881256123);
void car_h_26(double *state, double *unused, double *out_7176751423134518741);
void car_H_26(double *state, double *unused, double *out_116856664849560031);
void car_h_27(double *state, double *unused, double *out_2616145300960163738);
void car_H_27(double *state, double *unused, double *out_1320544395080831212);
void car_h_29(double *state, double *unused, double *out_2891339363244669627);
void car_H_29(double *state, double *unused, double *out_4005539051195648307);
void car_h_28(double *state, double *unused, double *out_5324054849208850906);
void car_H_28(double *state, double *unused, double *out_5475217348858250395);
void car_h_31(double *state, double *unused, double *out_934896574071798740);
void car_H_31(double *state, double *unused, double *out_3655292615901456621);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}